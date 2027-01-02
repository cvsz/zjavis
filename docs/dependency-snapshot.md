# Dependency version and wheel hash snapshots

The file `requirements-py314-linux-x86_64.lock.txt` records the full runtime
and development dependency closure on CORE (CPython 3.14.4, Linux x86_64,
2027-01-02). It excludes unrelated system packages.
`requirements-py314-linux-x86_64.hashes.txt` locks one exact compatible
wheel SHA256 per package for that **glibc/Linux** environment. It does not
qualify Windows, Alpine/musl, alternative architectures or Python versions.

CORE evidence: 63 official public PyPI wheels, 50,302,240 bytes, each
SHA256 independently matched against the release index. A fresh disposable
venv installed all 63 offline using the hash lock, with a clean `pip check`,
matching dependency closure, smoke imports and API app construction. These
results do not attest runtime, production data, Docker, or other platforms.

Reproduce in an isolated workspace (use a new empty wheelhouse and venv):

```sh
python3.14 -m pip --isolated download --only-binary=:all: --no-deps \
  --require-hashes --index-url https://pypi.org/simple \
  -r requirements-py314-linux-x86_64.hashes.txt -d /path/to/wheelhouse
python3.14 -m venv /path/to/clean-venv
/path/to/clean-venv/bin/python -m pip --isolated install --no-index \
  --find-links /path/to/wheelhouse --only-binary=:all: --no-deps \
  --require-hashes -r requirements-py314-linux-x86_64.hashes.txt
/path/to/clean-venv/bin/python -m pip check
/path/to/clean-venv/bin/python scripts/verify_dependency_snapshot.py
```

The verifier checks installed versions, active conditional dependencies and
extras, exact closure coverage, absence of direct-URL installations and
agreement between version and hash manifests. It does not install packages
or access a network. The pip hash gate verifies actual wheel bytes during
download and installation.

Optional dependency audit (using installed pip-audit, public package metadata):

```sh
python3.14 -m pip_audit -r requirements-py314-linux-x86_64.lock.txt --no-deps --disable-pip
```

Rerun against the intended exact snapshot before promotion. A snapshot
without known vulnerabilities at one point in time is not a perpetual
security guarantee. Other supported OS/Python combinations and the production
container need their own applicable wheel locks, verified installs,
dependency audit and full application checks. Never bypass hosted checks,
treat missing target evidence as a pass, or mutate the shared global
environment to match this lock.
