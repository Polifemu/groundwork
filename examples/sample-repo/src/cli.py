from __future__ import annotations

from src.config import load_config


def main() -> None:
    config = load_config("config.json")
    print(config.get("name", "groundwork"))


if __name__ == "__main__":
    main()
