import pytest

from agent import OpsPilotAgent
from core.mcp_gateway import McpGateway
from database.database import connect, init_db


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    p = tmp_path / "test.db"
    monkeypatch.setenv("OPSPILOT_DB_PATH", str(p))
    monkeypatch.setenv("OPSPILOT_MCP_MODE", "inprocess")
    monkeypatch.setenv("OPSPILOT_LLM_PROVIDER", "none")
    init_db(p)
    return p


@pytest.fixture
def conn(db_path):
    with connect(db_path) as c:
        yield c


@pytest.fixture
def gw(db_path):
    g = McpGateway("inprocess")
    yield g
    g.close()


@pytest.fixture
def agent(gw):
    return OpsPilotAgent(gw, checkpoint_path=":memory:")


def count(db_path, sql, params=()):
    with connect(db_path) as c:
        return c.execute(sql, params).fetchone()[0]
