import os
from glob import glob
from setuptools import find_packages, setup

package_name = 'podeamr'

setup(
    name=package_name,
    version='0.0.1',

    packages=find_packages(exclude=['test']),

    data_files=[
        (
            'share/ament_index/resource_index/packages',
            ['resource/' + package_name]
        ),
        (
            'share/' + package_name,
            ['package.xml']
        ),
        (
            os.path.join('share', package_name, 'launch'),
            glob('launch/*.launch.py')
        ),
        (
            os.path.join('share', package_name, 'config'),
            glob('config/*')
        ),
        (
            os.path.join('share', package_name, 'models'),
            glob('models/*.pt')
        ),
        (
            os.path.join('share', package_name, 'calibration'),
            glob('calibration/*.npz')
        ),
    ],

    install_requires=['setuptools'],
    zip_safe=False,

    maintainer='ane',
    maintainer_email='ane@example.com',

    description='PODE AMR Sensor Fusion, Avoidance and ArUco Docking',

    license='TODO',

    tests_require=['pytest'],

    entry_points={
        'console_scripts': [
            'sensor_fusion_avoid_learn_fleet = podeamr.sensor_fusion_avoid_learn_fleet:main',
            'sensor_fusion_avoid_learn = podeamr.sensor_fusion_avoid_learn:main',
            'aruco_parking_integrated = podeamr.aruco_parking_integrated:main',
        ],
    },
)
