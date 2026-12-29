"""Adapt the existing Gazebo dual URDF/SRDF without editing their source files."""
import math
from pathlib import Path
import xml.etree.ElementTree as ET

import yaml

SIDES = ('left', 'right')
LIMITS_DEG = ((-168, 168), (-135, 135), (-150, 150),
              (-145, 145), (-165, 165), (-180, 180))
# The left Pi SDK reports J5 as -155..160; the right Pi has -165..165.
LEFT_LIMITS_DEG = LIMITS_DEG[:4] + ((-155, 160),) + LIMITS_DEG[5:]


def add_fingertip_collision_extensions(robot):
    """Add the measured 20 mm beyond the distal finger meshes, along local +Y."""
    # The STL tip bounds plus their existing mesh origins end at Y=0.0532 m
    # (left finger) and Y=0.0536 m (right finger) in each link frame.
    for side in SIDES:
        for finger, center in (('left1', (0.0078, 0.0627, -0.0082)),
                               ('right1', (-0.0091, 0.0631, -0.0082))):
            link = robot.find(f"link[@name='{side}_gripper_{finger}']")
            if link is None:
                raise ValueError(f'Missing distal gripper link: {side} {finger}')
            collision = ET.SubElement(link, 'collision',
                                      name=f'{side}_{finger}_tip_extension')
            ET.SubElement(collision, 'origin',
                          xyz=' '.join(map(str, center)), rpy='0 0 0')
            geometry = ET.SubElement(collision, 'geometry')
            ET.SubElement(geometry, 'box', size='0.025 0.021 0.021')


def vector(value, label):
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f'{label}: expected three numbers')
    result = [float(v) for v in value]
    if not all(math.isfinite(v) for v in result):
        raise ValueError(f'{label}: nonfinite value')
    return result


def build_model(gazebo_share, layout_path, package_resolver):
    source = Path(gazebo_share)
    layout = yaml.safe_load(Path(layout_path).read_text())
    robot = ET.parse(source / 'urdf/dual/jetcobot_dual.urdf').getroot()
    semantic = ET.parse(source / 'config/dual/jetcobot_dual.srdf').getroot()
    planning = {'joint_limits': {}, 'default_velocity_scaling_factor': .1,
                'default_acceleration_scaling_factor': .1}
    for tag in ('gazebo', 'ros2_control', 'transmission'):
        for element in list(robot.findall(tag)):
            robot.remove(element)
    for side in SIDES:
        entry = layout[side]
        xyz = vector(entry['xyz'], f'{side}.xyz')
        rpy = [math.radians(v) for v in vector(entry['rpy_deg'], f'{side}.rpy_deg')]
        anchor = robot.find(f"joint[@name='{side}_world_to_dummy']/origin")
        if anchor is None:
            raise ValueError(f'Missing {side} base anchor')
        anchor.set('xyz', ' '.join(map(str, xyz)))
        anchor.set('rpy', ' '.join(map(str, rpy)))
        for index, (low, high) in enumerate(LEFT_LIMITS_DEG if side == 'left' else LIMITS_DEG, 1):
            name = f'{side}_{index}_Joint'
            limit = robot.find(f"joint[@name='{name}']/limit")
            if limit is None:
                raise ValueError(f'Missing limit: {name}')
            limit.set('lower', str(math.radians(low)))
            limit.set('upper', str(math.radians(high)))
            planning['joint_limits'][name] = {
                'has_position_limits': True, 'min_position': math.radians(low),
                'max_position': math.radians(high),
                'has_velocity_limits': True, 'max_velocity': .5,
                'has_acceleration_limits': True, 'max_acceleration': .5,
            }
        adjustment = float(entry.get('wrist_roll_adjust_deg', 0))
        if not math.isfinite(adjustment):
            raise ValueError('Nonfinite wrist adjustment')
        wrist = robot.find(f"joint[@name='{side}_6_Joint']/origin")
        roll, pitch, yaw = map(float, wrist.get('rpy', '0 0 0').split())
        wrist.set('rpy', f'{roll + math.radians(adjustment)} {pitch} {yaw}')
        planning['joint_limits'][f'{side}_gripper_controller'] = {
            'has_velocity_limits': True, 'max_velocity': .2,
            'has_acceleration_limits': True, 'max_acceleration': .5,
        }
        effector = semantic.find(f"end_effector[@name='gripper_{side}']")
        if effector is None:
            raise ValueError(f'Missing {side} end effector')
        effector.set('parent_link', f'{side}_TCP')
        effector.set('parent_group', f'arm_{side}')
    add_fingertip_collision_extensions(robot)
    # Measured physical observation poses supplied by the user (degrees).
    for state in list(semantic.findall('group_state')):
        if state.get('group') in ('arm_left', 'arm_right', 'both_arms'):
            semantic.remove(state)
    # Left: measured with the full ArUco board visible on 2026-11-25 12:38.
    # Right: fixed stereo reference from the 2026-11-23 21:02 board capture.
    see_center_deg = {
        'left': (-103.53, 54.31, -72.86, -44.12, -10.37, -11.07),
        'right': (70.75, 47.54, -69.16, -49.57, -5.62, -2.54),  # 2026-12-03: right base rotated +90 deg -> right J1 = old - 90 (same pose in space)
    }
    see_center_rad = {side: tuple(map(math.radians, angles))
                      for side, angles in see_center_deg.items()}
    # 2026-11-24: fixed pose straight above the case center (TCP +Z down,
    # TCP Y parallel to base Y, closed tips ~75 mm above the rim), from offline
    # URDF IK. Place route: lift -> see_center -> pre_place -> vertical descent.
    # Not yet checked against the real case / peer arm.
    pre_place_deg = {
        'left': (-20.2, -30.7, -45.6, -13.6, 0.0, 69.8),
        'right': (-36.6, -32.6, -51.6, -5.8, 0.0, -36.5),  # 2026-12-03: right base rotated +90 deg -> right J1 = old - 90 (same pose in space)
    }
    # 2026-11-27 offline FK candidates for the side scan poses
    # (docs/설계안_작업공간_전체_보기.md 4.2). Not yet checked in MoveIt / real.
    # 2026-11-28: see_left recomputed inside the SDK limits - 5 deg, J6 free,
    # image not rotated more than 90 deg vs see_center. Left: H250 (camera
    # 250 mm instead of 282 so J3 bends like see_center). Right: R1.
    scan_deg = {
        'see_left': {
            'left': (-156.1, 57.3, -81.9, -42.6, -3.4, -70.1),
            'right': (48.6, 48.8, -95.2, -12.9, -9.2, -18.0),  # 2026-12-03: right base rotated +90 deg -> right J1 = old - 90 (same pose in space)
        },
        'see_right': {
            'left': (-124.4, 14.8, -79.1, 3.1, 15.7, -8.1),
            # 2026-11-28: 11-27 value had the right finger touching right_1_Link
            # in MoveIt; recomputed with the MoveIt state validity check, aim
            # moved to y -28 cm (left base) so less of the image is outside.
            'right': (65.0, 61.9, -50.0, -77.5, 14.5, -16.3),  # 2026-12-03: right base rotated +90 deg -> right J1 = old - 90 (same pose in space)
        },
    }
    for side in SIDES:
        home = ET.SubElement(semantic, 'group_state', name='home', group=f'arm_{side}')
        for index in range(1, 7):
            ET.SubElement(home, 'joint', name=f'{side}_{index}_Joint', value='0')
        see_center = ET.SubElement(semantic, 'group_state', name='see_center', group=f'arm_{side}')
        for index, radians in enumerate(see_center_rad[side], 1):
            ET.SubElement(see_center, 'joint', name=f'{side}_{index}_Joint',
                           value=str(radians))
        pre_place = ET.SubElement(semantic, 'group_state', name='pre_place', group=f'arm_{side}')
        for index, degrees in enumerate(pre_place_deg[side], 1):
            ET.SubElement(pre_place, 'joint', name=f'{side}_{index}_Joint',
                           value=str(math.radians(degrees)))
        for name, poses in scan_deg.items():
            scan = ET.SubElement(semantic, 'group_state', name=name, group=f'arm_{side}')
            for index, degrees in enumerate(poses[side], 1):
                ET.SubElement(scan, 'joint', name=f'{side}_{index}_Joint',
                               value=str(math.radians(degrees)))
    for mesh in robot.iter('mesh'):
        uri = mesh.get('filename', '')
        if uri.startswith('package://'):
            package, relative = uri[len('package://'):].split('/', 1)
            path = Path(package_resolver(package)) / relative
            if not path.is_file():
                raise FileNotFoundError(path)
            mesh.set('filename', path.resolve().as_uri())
    kinematics = yaml.safe_load((source / 'config/dual/kinematics.yaml').read_text())
    for values in kinematics.values():
        values['kinematics_solver_timeout'] = .05
    return {'robot_description': ET.tostring(robot, encoding='unicode'),
            'robot_description_semantic': ET.tostring(semantic, encoding='unicode'),
            'robot_description_kinematics': kinematics,
            'robot_description_planning': planning, 'use_sim_time': False}
