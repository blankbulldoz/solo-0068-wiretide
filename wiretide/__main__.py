"""Start the local Wiretide HTTP workbench."""
import argparse
from pathlib import Path

from wiretide.web.http import Server


def main():
    parser = argparse.ArgumentParser(description='帧汐以太网出口验算台')
    parser.add_argument('--port', type=int, default=8768)
    parser.add_argument('--archive', type=Path, default=Path('.wiretide-archive'))
    options = parser.parse_args()
    with Server(options.port, options.archive) as server:
        print(f'帧汐 http://127.0.0.1:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
