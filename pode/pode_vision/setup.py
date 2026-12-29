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
        (f"share/{PACKAGE}/config", glob("config/*.xml")),
        (f"share/{PACKAGE}/launch", glob("launch/*.launch.py")),
        (f"share/{PACKAGE}/scripts", ["scripts/camera_tx.sh"]),
    ],
    install_requires=["setuptools"],
    tests_require=["pytest"],
    zip_safe=True,
    entry_points={"console_scripts": [
        f"camera_rx = {PACKAGE}.camera_rx:main",
        f"detector = {PACKAGE}.detector:main",
        f"track_node = {PACKAGE}.track_node:main",
    ]},
)
