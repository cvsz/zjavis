"""Exercise the actual dashboard signout handler with a synthetic fetch."""

import shutil
import subprocess
from pathlib import Path

import pytest

ASSET = Path(__file__).resolve().parents[2] / "src/jarvis/ui/assets/dashboard.js"
NODE = shutil.which("node")


@pytest.mark.skipif(
    NODE is None, reason="Node.js unavailable for browser script fixture"
)
@pytest.mark.parametrize("outcome", ["204", "401", "503", "network"])
def test_dashboard_logout_revocation_before_local_clear(outcome):
    script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const outcome = process.argv[1];
const path = process.argv[2];
const store = new Map([['jarvis_token', 'fixture-token'], ['jarvis_user', 'fixture']]);
const redirects = [];
let handler;
let revocations = 0;
const signout = { disabled: false, addEventListener: (type, fn) => { if (type === 'click') handler = fn; } };
const toast = { textContent: '', classList: { add() {}, remove() {} }};
const context = vm.createContext({
  localStorage: { getItem: key => store.get(key), removeItem: key => store.delete(key) },
  window: { location: { replace: path => redirects.push(path) } },
  document: { getElementById: id => id === 'signoutBtn' ? signout : toast, addEventListener() {} },
  setTimeout, clearTimeout, setInterval: () => 0, AbortController,
  fetch: async (url, options) => {
    // Leave unrelated startup requests pending; no network traffic.
    if (url !== '/api/v1/auth/logout') return new Promise(() => {});
    revocations++;
    assert.equal(options.method, 'POST');
    assert.equal(options.headers.Authorization, 'Bearer fixture-token');
    assert.equal(store.get('jarvis_token'), 'fixture-token');
    if (outcome === 'network') throw new Error('synthetic connection failure');
    return { status: Number(outcome) };
  }
});
vm.runInContext(fs.readFileSync(path, 'utf8'), context);
(async () => {
  assert.equal(typeof handler, 'function');
  await handler({ currentTarget: signout });
  assert.equal(revocations, 1);
  if (outcome === '204' || outcome === '401') {
    assert.equal(store.has('jarvis_token'), false);
    assert.equal(store.has('jarvis_user'), false);
    assert.deepEqual(redirects, ['/login']);
  } else {
    assert.equal(store.get('jarvis_token'), 'fixture-token');
    assert.equal(signout.disabled, false);
    assert.equal(redirects.length, 0);
    assert.match(toast.textContent, /sign out.*not confirmed/i);
  }
})().catch(error => { console.error(error.message); process.exitCode = 1; });
"""
    result = subprocess.run(
        [NODE, "-e", script, outcome, str(ASSET)],
        check=False,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.asyncio
async def test_actual_signed_bearer_is_revoked_and_other_session_survives():
    import hashlib
    from datetime import UTC, datetime, timedelta
    from uuid import uuid4

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from sqlalchemy.orm.attributes import set_committed_value

    from jarvis.api.auth import logout
    from jarvis.auth import get_current_user
    from jarvis.core.exceptions import AuthenticationError
    from jarvis.core.security import create_access_token, hash_password
    from jarvis.db.models import Organization, Tenant, User
    from jarvis.db.models import Session as DbSession

    class ResultAdapter:
        def __init__(self, result):
            self.result = result

        def scalar_one_or_none(self):
            row = self.result.scalar_one_or_none()
            # SQLite does not preserve timezone offsets; the production
            # PostgreSQL DateTime(timezone=True) column does. Adapt this fixture only.
            if isinstance(row, DbSession) and row.expires_at.tzinfo is None:
                set_committed_value(
                    row, "expires_at", row.expires_at.replace(tzinfo=UTC)
                )
            return row

    class SessionAdapter:
        def __init__(self, session):
            self.session = session

        async def execute(self, statement):
            return ResultAdapter(self.session.execute(statement))

        async def commit(self):
            self.session.commit()

        async def rollback(self):
            self.session.rollback()

        def add(self, value):
            self.session.add(value)

    engine = create_engine("sqlite://")
    for model in (Organization, User, Tenant, DbSession):
        model.__table__.create(engine)
    try:
        with Session(engine) as session:
            org = Organization(name="fixture", slug="fixture")
            session.add(org)
            session.flush()
            user = User(
                organization_id=org.id,
                username="fixture",
                email="fixture@example.invalid",
                password_hash=hash_password("fixture"),
                is_active=True,
            )
            tenant = Tenant(
                organization_id=org.id,
                name="fixture",
                slug=uuid4().hex,
                is_active=True,
            )
            session.add_all([user, tenant])
            session.flush()
            first = create_access_token(str(user.id))
            second = create_access_token(str(user.id))
            assert first != second
            for bearer in (first, second):
                session.add(
                    DbSession(
                        user_id=user.id,
                        tenant_id=tenant.id,
                        token_hash=hashlib.sha256(bearer.encode()).hexdigest(),
                        expires_at=datetime.now(UTC) + timedelta(minutes=10),
                        is_revoked=False,
                    )
                )
            session.commit()
            user_id = user.id
        with Session(engine) as session:
            adapter = SessionAdapter(session)
            assert (await get_current_user(adapter, f"Bearer {first}")).id == user_id
            await logout(session=adapter, authorization=f"Bearer {first}")
        with Session(engine) as session:
            adapter = SessionAdapter(session)
            with pytest.raises(AuthenticationError):
                await get_current_user(adapter, f"Bearer {first}")
            assert (await get_current_user(adapter, f"Bearer {second}")).id == user_id
    finally:
        engine.dispose()
