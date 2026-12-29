from glob import glob

from setuptools import find_packages, setup

package_name = "phony"

setup(
    name=package_name,
    version="0.1.0",
    packages=find_packages(),
    # pi_scripts/*.py는 PC에서 import하지 않고 읽어서 ssh로 보낸다. 패키지에 같이 설치된다.
    package_data={package_name: ["pi_scripts/*.py"]},
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/" + package_name]),
        ("share/" + package_name, ["package.xml", "README.md"]),
        ("share/" + package_name + "/launch", glob("launch/*.launch.py")),
        ("share/" + package_name + "/config", glob("config/*.yaml")),
    ],
    install_requires=["setuptools"],
    tests_require=["pytest"],  # 팀 개발 규칙: 없으면 colcon이 시험을 돌리지 않음
    zip_safe=False,
    entry_points={"console_scripts": [
        "swap_node = phony.swap_node:main",
        "arm_home = phony.arm_home:main",         # 팔이 HOME인지 확인하고 막음 풀기 (사람이 쓰는 도구)
        "vision_test = phony.vision_test:main",   # 입고 단독 시험 (카메라 화면 + SPACE)
    ]},
)
