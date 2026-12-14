from pathlib import Path
import shutil


PROJECT_ROOT = Path(__file__).resolve().parent
STATIC_SOURCE = PROJECT_ROOT / "bazar-store" / "core" / "static"
PUBLIC_STATIC = PROJECT_ROOT / "public" / "static"


def main():
    PUBLIC_STATIC.parent.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(PUBLIC_STATIC, ignore_errors=True)
    shutil.copytree(STATIC_SOURCE, PUBLIC_STATIC)


if __name__ == "__main__":
    main()
