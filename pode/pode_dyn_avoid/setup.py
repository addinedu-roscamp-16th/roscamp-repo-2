from setuptools import setup

setup(
    name='pode_dyn_avoid',
    version='0.1.0',
    packages=['pode_dyn_avoid'],
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/pode_dyn_avoid']),
        ('share/pode_dyn_avoid', ['package.xml', 'README.md']),
    ],
    install_requires=['setuptools'],
    tests_require=['pytest'],
    zip_safe=True,
    entry_points={'console_scripts': [
        'dyn_switch = pode_dyn_avoid.dyn_switch:main',
    ]},
)
