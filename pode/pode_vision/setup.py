from glob import glob

from setuptools import setup

PACKAGE = "pode_vision"

setup(
    name=PACKAGE,
    version="0.1.0",
    packages=[PACKAGE],
    data_files=[
        ("share/ament_index/resource_index/packages", [f"resource/{PACKAGE}"]),
        (f"share/{PACKAGE}", ["package.xml"]),
        (f"share/{PACKAGE}/calib", glob("calib/*.npz")),
    ],
    install_requires=["setuptools"],
    tests_require=["pytest"],
    zip_safe=True,
    entry_points={"console_scripts": [
        f"camera_rx = {PACKAGE}.camera_rx:main",
        f"person_detector = {PACKAGE}.person_detector:main",
    ]},
)
