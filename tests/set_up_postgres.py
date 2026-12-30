"""For CI: install Loji's own PostgreSQL in a folder, stop and start it once, and print a database URL for test_library.py.
  python tests/set_up_postgres.py <folder>"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from loji.postgres import Postgres  # noqa: E402

server = Postgres(Path(sys.argv[1]).resolve(), 54329)
server.install(lambda text: print(text, file=sys.stderr))
server.stop()
assert not server.running()
server.start()
assert server.installed() and server.running()
print("postgresql://{user}:{password}@{host}:{port}/{dbname}".format(**server.login()))
