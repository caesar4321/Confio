"""Stage hashed landing assets before switching templates/index.html. Never expose .env."""
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

release = Path(__file__).resolve().parent
web = release.parent
static = web / "build/static"
env = {}
for line in (web / ".env").read_text().splitlines():
    key, _, value = line.partition("=")
    if key.startswith("REACT_APP_FIREBASE_"):
        env[key] = value.strip().strip('"').strip("'")

pending = []
for name, digest in json.loads((release / "manifest.json").read_text()).items():
    target = static / name
    if target.is_file() and sha256(target.read_bytes()).hexdigest() == digest:
        continue
    if target.exists():
        raise RuntimeError(f"Unexpected existing asset: {name}")
    if name.startswith("media/fio-social."):
        data = (web / "src/images/fio-social.png").read_bytes()
    elif name.startswith("media/correo."):
        data = (web / "src/images/screens/correo.jpg").read_bytes()
    elif name.endswith(".js"):
        template = (release / (target.name + ".in")).read_text()
        data = re.sub(r'"__(REACT_APP_FIREBASE_[A-Z_]+)__"',
                      lambda m: json.dumps(env[m[1]]), template).encode()
    else:
        data = (release / target.name).read_bytes()
    if sha256(data).hexdigest() != digest:
        raise RuntimeError(f"Build mismatch: {name}")
    pending.append((target, data))

for target, data in pending:
    with NamedTemporaryFile(dir=target.parent, delete=False) as f:
        f.write(data)
    source = Path(f.name)
    source.chmod(0o644)
    source.replace(target)
print("Verified landing assets, installed", len(pending))

# WhiteNoise can serve this file before the Django llms_txt view.
guidance = (web / "public/llms.txt").read_bytes()
published = web / "build/llms.txt"
if not published.exists() or published.read_bytes() != guidance:
    with NamedTemporaryFile(dir=published.parent, delete=False) as f:
        f.write(guidance)
    source = Path(f.name)
    source.chmod(0o644)
    source.replace(published)
