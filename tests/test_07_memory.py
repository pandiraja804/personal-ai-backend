"""Module 6 – Personal Memory & profile."""
import pytest


def last_system_prompt(fake_ai):
    return [c for c in fake_ai.calls if c[0] == "text"][-1][1]


def test_profile_get_and_update(client):
    d = client.get("/api/v1/memory/profile").get_json()["data"]
    assert d["profile"]["skills"] == []
    r = client.put("/api/v1/memory/profile", json={
        "name": "Raja", "preferred_language": "ta", "occupation": "Full-stack developer",
        "skills": ["Python", "Angular", "Python"], "learning_interests": ["AI agents"],
        "preferences": {"work_style": "morning focus", "reminders": True}})
    d = r.get_json()["data"]
    assert r.status_code == 200
    assert d["user"]["name"] == "Raja" and d["user"]["preferred_language"] == "ta"
    assert d["profile"]["skills"] == ["Python", "Angular"]  # de-duplicated
    assert d["profile"]["preferences"]["reminders"] is True


@pytest.mark.parametrize("body", [{"skills": "Python"}, {"skills": [""]}, {"preferred_language": "fr"},
                                  {"preferences": {"x": {"nested": 1}}}, {"name": ""}, {"occupation": "x" * 151}])
def test_profile_validation(client, body):
    assert client.patch("/api/v1/memory/profile", json=body).status_code == 422


def test_memory_crud(client):
    r = client.post("/api/v1/memory/memories", json={"category": "goal", "content": "Get AWS certified by June",
                                                     "importance": 5, "tags": ["career"]})
    assert r.status_code == 201
    mid = r.get_json()["data"]["id"]
    assert r.get_json()["data"]["title"] == "Get AWS certified by June"
    client.post("/api/v1/memory/memories", json={"category": "preference", "title": "Food",
                                                 "content": "Vegetarian"})
    assert len(client.get("/api/v1/memory/memories").get_json()["data"]) == 2
    assert len(client.get("/api/v1/memory/memories?category=goal").get_json()["data"]) == 1
    assert len(client.get("/api/v1/memory/memories?q=AWS").get_json()["data"]) == 1
    r = client.patch(f"/api/v1/memory/memories/{mid}", json={"is_active": False})
    assert r.get_json()["data"]["is_active"] is False
    assert len(client.get("/api/v1/memory/memories").get_json()["data"]) == 1
    assert len(client.get("/api/v1/memory/memories?include_inactive=true").get_json()["data"]) == 2
    assert client.delete(f"/api/v1/memory/memories/{mid}").status_code == 200
    assert client.get(f"/api/v1/memory/memories/{mid}").status_code == 404


@pytest.mark.parametrize("body", [{}, {"category": "secret", "content": "x"}, {"category": "goal", "content": ""},
                                  {"category": "goal", "content": "x", "importance": 0}])
def test_memory_validation(client, body):
    assert client.post("/api/v1/memory/memories", json=body).status_code == 422


def test_profile_and_relevant_memories_in_chat_context(client, fake_ai):
    client.put("/api/v1/memory/profile", json={"name": "Raja", "occupation": "Developer"})
    client.post("/api/v1/memory/memories", json={"category": "goal", "content": "Become an AI engineer", "importance": 5})
    client.post("/api/v1/memory/memories", json={"category": "preference", "content": "Likes filter coffee",
                                                 "importance": 2})
    client.post("/api/v1/memory/memories", json={"category": "other", "content": "Has a cat named Milo",
                                                 "importance": 1})
    fake_ai.json_responses.append({"intent": "GENERAL_CHAT", "entities": {}})
    client.post("/api/v1/chat/messages", json={"message": "Suggest a coffee break idea"})
    sp = last_system_prompt(fake_ai)
    assert "Name: Raja" in sp and "Occupation: Developer" in sp
    assert "filter coffee" in sp               # keyword relevant -> included
    assert "Become an AI engineer" not in sp   # unrelated memories are NOT injected (even high importance)
    assert "Milo" not in sp                    # irrelevant + low importance excluded


def test_normal_chat_does_not_create_memories(client, fake_ai):
    fake_ai.json_responses.append({"intent": "GENERAL_CHAT", "entities": {}})
    client.post("/api/v1/chat/messages", json={"message": "I am feeling great today and I love biryani"})
    assert client.get("/api/v1/memory/memories").get_json()["data"] == []


def test_explicit_remember_via_chat(client, fake_ai):
    fake_ai.json_responses.append({"intent": "MEMORY_SAVE", "entities": {
        "memory_text": "I prefer deep work in the morning", "memory_category": "preference"}})
    d = client.post("/api/v1/chat/messages", json={"message": "Remember that I prefer deep work in the morning"}).get_json()["data"]
    assert d["data"]["memory"]["source"] == "chat_confirmed"
    mems = client.get("/api/v1/memory/memories").get_json()["data"]
    assert mems[0]["content"] == "I prefer deep work in the morning" and mems[0]["category"] == "preference"


def test_memory_query_via_chat(client, fake_ai):
    fake_ai.json_responses.append({"intent": "PERSONAL_MEMORY_QUERY", "entities": {}})
    client.post("/api/v1/chat/messages", json={"message": "What do you know about me?"})
    assert "Do NOT invent personal facts" in last_system_prompt(fake_ai)
