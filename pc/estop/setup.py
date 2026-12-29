from setuptools import setup

setup(
    name='estop',
    version='0.1.0',
    packages=['estop'],
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/estop']),
        ('share/estop', ['package.xml']),
    ],
    install_requires=['setuptools'],
    tests_require=['pytest'],
    zip_safe=True,
    entry_points={'console_scripts': [
        'estop_node = estop.estop_node:main',
        'estop_stub = estop.estop_stub:main',
    ]},
)
