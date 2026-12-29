# ---- pode_aisle_first 패키지 설치 설정 ----
from setuptools import setup

setup(
    name='pode_aisle_first',
    version='0.1.0',
    packages=['pode_aisle_first'],
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/pode_aisle_first']),
        ('share/pode_aisle_first', ['package.xml']),
    ],
    install_requires=['setuptools'],
    tests_require=['pytest'],
    zip_safe=True,
    entry_points={'console_scripts': [
        'aisle_first = pode_aisle_first.node:main',
    ]},
)
