import pytest
from starlette.testclient import TestClient

from common_server.server import A2AServer, InMemoryTaskManager, bearer_auth
from common_server.types import Artifact, SendTaskResponse, TaskState, TaskStatus, TextPart

HIDDEN = "a\u200bb\U000e0041c\u202e"


class EchoTaskManager(InMemoryTaskManager):
    def __init__(self):
        super().__init__()
        self.seen = []

    async def on_send_task(self, request):
        await self.upsert_task(request.params)
        text = request.params.message.parts[0].text
        self.seen.append(text)
        state = TaskState.INPUT_REQUIRED if text == "more" else TaskState.COMPLETED
        task = await self.update_store(
            request.params.id,
            TaskStatus(state=state),
            [Artifact(parts=[TextPart(text="reply\u200b")])],
        )
        return SendTaskResponse(id=request.id, result=task)

    async def on_send_task_subscribe(self, request):
        pass


def rpc(client, method, params, token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    return client.post("/", json=body, headers=headers)


def send(client, task_id, text, token=None):
    message = {"role": "user", "parts": [{"type": "text", "text": text}]}
    return rpc(client, "tasks/send", {"id": task_id, "message": message}, token)


@pytest.fixture
def manager():
    return EchoTaskManager()


@pytest.fixture
def client(manager):
    server = A2AServer(task_manager=manager, authenticate=bearer_auth({"ta": "alice", "tb": "bob"}))
    return TestClient(server.app)


def test_requires_credential(client, manager):
    assert send(client, "t", "hi").status_code == 401
    assert send(client, "t", "hi", "wrong").status_code == 401
    assert manager.seen == []


def test_tasks_are_private_to_their_caller(client, manager):
    send(client, "t", "more", "ta")
    push = {"id": "t", "pushNotificationConfig": {"url": "http://example.test"}}
    assert rpc(client, "tasks/get", {"id": "t", "historyLength": 50}, "tb").json()["error"]["code"] == -32001
    assert rpc(client, "tasks/cancel", {"id": "t"}, "tb").json()["error"]["code"] == -32001
    assert rpc(client, "tasks/pushNotification/set", push, "tb").json()["error"]
    assert send(client, "t", "intrude", "tb").json()["error"]["code"] == -32001
    assert manager.seen == ["more"]
    history = rpc(client, "tasks/get", {"id": "t", "historyLength": 50}, "ta").json()["result"]["history"]
    assert len(history) == 1
    assert send(client, "t", "follow up", "ta").json()["result"]


@pytest.mark.parametrize("state", [TaskState.COMPLETED, TaskState.CANCELED, TaskState.FAILED])
def test_finished_task_is_closed(client, manager, state):
    send(client, "t", "one", "ta")
    manager.tasks["t"].status = TaskStatus(state=state)
    assert send(client, "t", "two", "ta").json()["error"]["code"] == -32602
    assert manager.seen == ["one"]


def test_invisible_characters_are_removed(client, manager):
    result = send(client, "t", HIDDEN, "ta").json()["result"]
    assert manager.seen == ["abc"]
    assert result["artifacts"][0]["parts"][0]["text"] == "reply"
    # ZWJ emoji sequences survive
    send(client, "u", "\U0001f469\u200d\U0001f4bb", "ta")
    assert manager.seen[-1] == "\U0001f469\u200d\U0001f4bb"


def test_without_auth_only_local_requests(manager):
    app = A2AServer(task_manager=manager).app
    assert send(TestClient(app, client=("10.0.0.5", 1)), "t", "hi").status_code == 401
    assert send(TestClient(app, client=("127.0.0.1", 1)), "t", "hi").status_code == 200


def test_refuses_to_start_exposed_without_auth():
    assert A2AServer().host == "127.0.0.1"
    with pytest.raises(ValueError, match="authenticate"):
        A2AServer(host="0.0.0.0", agent_card=object(), task_manager=object()).start()


def test_async_authenticate_hook_can_reject(manager):
    async def reject(request):
        return None

    client = TestClient(A2AServer(task_manager=manager, authenticate=reject).app)
    assert send(client, "t", "hi").status_code == 401
