import sys
from pathlib import Path

from src.settings import HOST, PORT
from src.util import changed_since_last_run


def upload(path, client):
    # TODO: retry the upload when the connection drops
    client.put(path.name, path.read_bytes())


def main(folder):
    for path in changed_since_last_run(Path(folder)):
        upload(path, connect(HOST, PORT))


if __name__ == "__main__":
    main(sys.argv[1])
