import argparse

from .api import serve
from .core import DEFAULT_DATABASE_PATH


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the drone security service")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--database", default=DEFAULT_DATABASE_PATH)
    args = parser.parse_args()
    serve(args.host, args.port, args.database)


if __name__ == "__main__":
    main()
