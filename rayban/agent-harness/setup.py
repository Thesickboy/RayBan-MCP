from setuptools import find_namespace_packages, setup

setup(
    name="cli-anything-rayban",
    version="0.1.0",
    description="Harnais CLI-Anything + serveur MCP pour lunettes Ray-Ban Meta (via l'app iPhone RayBan Bridge)",
    packages=find_namespace_packages(include=["cli_anything.*"]),
    install_requires=[
        "click>=8.0.0",
        "prompt-toolkit>=3.0.0",
        "requests>=2.28.0",
    ],
    extras_require={
        "mcp": ["mcp>=2.0"],
        "voice": ["piper-tts>=1.3"],  # GPL-3.0, facultatif : voix fabriquée sur le PC
        "stt": ["faster-whisper>=1.0"],  # MIT, facultatif : transcription Whisper sur le PC
        "speaker": ["sherpa-onnx>=1.10", "numpy"],  # Apache-2.0, facultatif : reconnaître ta voix
        "test": ["pytest>=7", "pillow>=10"],
    },
    entry_points={
        "console_scripts": [
            "cli-anything-rayban=cli_anything.rayban.rayban_cli:main",
            "cli-anything-rayban-mcp=cli_anything.rayban.mcp_server:main",
        ],
    },
    package_data={"cli_anything.rayban": ["skills/*.md", "README.md", "tests/TEST.md"]},
    include_package_data=True,
    python_requires=">=3.10",
    license="MIT",
    url="https://github.com/Thesickboy/RayBan-MCP",
)
