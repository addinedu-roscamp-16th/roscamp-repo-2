from setuptools import find_packages, setup

setup(
    name='arm_stand_box',
    version='0.1.0',
    packages=find_packages(exclude=['test']),
    # 가중치 · 보정 파일은 ROS 없는 가상환경에서도 읽도록 share가 아니라 파이썬 패키지 안에 둔다.
    package_data={'arm_stand_box': ['assets/*/*', 'profiles/*.toml', 'config/*.toml']},
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/arm_stand_box']),
        ('share/arm_stand_box', ['package.xml', 'README.md', 'requirements-runtime.txt']),
        ('share/arm_stand_box/pi', ['pi/jetcobot_relay.py']),
        ('share/arm_stand_box/launch', ['launch/stand_box.launch.py']),
        ('share/arm_stand_box/config', ['config/stand_box_node.yaml']),
    ],
    install_requires=['setuptools'],
    tests_require=['pytest'],
    zip_safe=False,
    entry_points={'console_scripts': [
        'stand_box_node = arm_stand_box.node:main',
        'record_pick_poses = arm_stand_box.record_poses:main',
    ]},
)
