from setuptools import setup

setup(
    name='pode_avoidance',
    version='0.1.0',
    packages=['pode_avoidance'],
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/pode_avoidance']),
        ('share/pode_avoidance', ['package.xml', 'README.lidar_avoidance.md']),
        ('share/pode_avoidance/params', ['params/avoidance.yaml']),
        ('share/pode_avoidance/launch', ['launch/avoidance.launch.py', 'launch/lidar_avoidance.launch.py', 'launch/drive_selector.launch.py']),
    ],
    install_requires=['setuptools'],
    tests_require=['pytest'],
    zip_safe=True,
    entry_points={'console_scripts': [
        'vision_stand_in = pode_avoidance.vision_stand_in:main',
        'lidar_avoidance = pode_avoidance.lidar_avoidance:main',
        'drive_selector = pode_avoidance.drive_selector:main',
    ]},
)
