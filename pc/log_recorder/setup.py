from setuptools import find_packages, setup

setup(
    name='log_recorder',
    version='0.1.0',
    packages=find_packages(exclude=['test']),
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/log_recorder']),
        ('share/log_recorder', ['package.xml']),
        ('share/log_recorder/config', ['config/topics.yaml']),
    ],
    install_requires=['setuptools'],
    tests_require=['pytest'],
    zip_safe=True,
    entry_points={'console_scripts': [
        'log_recorder = log_recorder.main:main',
    ]},
)
