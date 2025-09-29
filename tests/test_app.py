from __future__ import annotations

import importlib
import os
from typing import Iterator

import pytest
from sqlalchemy import select


@pytest.fixture
def app_module(tmp_path, monkeypatch) -> Iterator[object]:
    """Reload the Flask app with an isolated SQLite database."""
    db_path = tmp_path / "test.db"
    monkeypatch.setenv("VS_DATA_DATABASE_URL", f"sqlite:///{db_path}")
    monkeypatch.setenv("VS_DATA_SECRET_KEY", "test-secret")

    import main

    importlib.reload(main)
    main.Base.metadata.drop_all(bind=main.engine)
    main.Base.metadata.create_all(bind=main.engine)
    main.app.config.update(TESTING=True)

    yield main


@pytest.fixture
def client(app_module):
    with app_module.app.test_client() as client:
        yield client


def register(client, username="alpha", password="secret"):
    return client.post(
        "/register",
        data={"username": username, "password": password, "confirm": password},
        follow_redirects=True,
    )


def login(client, username="alpha", password="secret"):
    return client.post(
        "/login",
        data={"username": username, "password": password},
        follow_redirects=True,
    )


def add_squad(client, name, power):
    return client.post(
        "/dashboard",
        data={"name": name, "power": str(power)},
        follow_redirects=True,
    )


def set_hq(client, level):
    return client.post(
        "/account/hq",
        data={"hq_level": str(level)},
        follow_redirects=True,
    )


def login_admin(client, password="admin"):
    return client.post(
        "/login",
        data={"username": "admin", "password": password},
        follow_redirects=True,
    )


def prepare_admin_session(client, new_password="admin-strong"):
    response = login_admin(client)
    assert b"You must set a new password" in response.data
    change = client.post(
        "/account/password",
        data={
            "current_password": "admin",
            "new_password": new_password,
            "confirm_password": new_password,
        },
        follow_redirects=True,
    )
    assert b"Password updated successfully." in change.data
    return new_password


def test_registration_creates_user(app_module, client):
    response = register(client)
    assert b"Account created. Please log in." in response.data

    with app_module.SessionLocal() as session:
        user = session.execute(select(app_module.User).where(app_module.User.username == "alpha")).scalar_one()
        assert user.username == "alpha"


def test_registration_rejects_duplicate_username(app_module, client):
    register(client)
    response = register(client)
    assert b"Username is already taken." in response.data


def test_login_success_and_dashboard_access(app_module, client):
    register(client)
    response = login(client)
    assert b"Welcome back!" in response.data
    assert b"Add Squad" in response.data


def test_login_invalid_credentials(app_module, client):
    register(client)
    response = client.post(
        "/login",
        data={"username": "alpha", "password": "wrong"},
        follow_redirects=True,
    )
    assert b"Invalid username or password." in response.data


def test_logout_requires_relogin(app_module, client):
    register(client)
    login(client)
    response = client.post("/logout", follow_redirects=True)
    assert b"You have been logged out." in response.data

    gated = client.get("/dashboard", follow_redirects=True)
    assert b"Please log in to continue." in gated.data


def test_add_squad_and_limit_enforced(app_module, client):
    register(client)
    login(client)

    for name, power in zip(("A", "B", "C", "D"), (100, 200, 300, 400)):
        response = add_squad(client, name, power)
        assert b"Squad added." in response.data

    limit_response = add_squad(client, "A", 500)
    assert b"You already have the maximum of four squads." in limit_response.data

    with app_module.SessionLocal() as session:
        squads = session.execute(select(app_module.Squad)).scalars().all()
        assert len(squads) == 4


def test_update_hq_level_with_validation(app_module, client):
    register(client)
    login(client)

    missing = client.post("/account/hq", data={"hq_level": ""}, follow_redirects=True)
    assert b"HQ level is required." in missing.data

    not_number = client.post("/account/hq", data={"hq_level": "abc"}, follow_redirects=True)
    assert b"HQ level must be a number." in not_number.data

    out_of_range = set_hq(client, 40)
    assert b"HQ level must be between 1 and 35." in out_of_range.data

    success = set_hq(client, 20)
    assert b"HQ level updated." in success.data

    with app_module.SessionLocal() as session:
        user = session.execute(select(app_module.User).where(app_module.User.username == "alpha")).scalar_one()
        assert user.hq_level == 20


def test_add_squad_validations(app_module, client):
    register(client)
    login(client)

    bad_name = add_squad(client, "Z", 100)
    assert b"Squad must be one of A, B, C, or D." in bad_name.data

    bad_power = client.post(
        "/dashboard",
        data={"name": "A", "power": "not-a-number"},
        follow_redirects=True,
    )
    assert b"Power must be a whole number." in bad_power.data

    success = add_squad(client, "A", 150)
    assert b"Squad added." in success.data


def test_update_squad_changes_name_and_power(app_module, client):
    register(client)
    login(client)
    add_squad(client, "A", 100)

    with app_module.SessionLocal() as session:
        squad = session.execute(select(app_module.Squad)).scalar_one()
        squad_id = squad.id

    response = client.post(
        f"/squads/{squad_id}/update",
        data={"name": "B", "power": "250"},
        follow_redirects=True,
    )
    assert b"Squad updated." in response.data

    with app_module.SessionLocal() as session:
        updated = session.get(app_module.Squad, squad_id)
        assert updated.name == "B"
        assert updated.power == 250


def test_delete_squad_removes_record(app_module, client):
    register(client)
    login(client)
    add_squad(client, "A", 120)

    with app_module.SessionLocal() as session:
        squad = session.execute(select(app_module.Squad)).scalar_one()
        squad_id = squad.id

    response = client.post(f"/squads/{squad_id}/delete", follow_redirects=True)
    assert b"Squad removed." in response.data

    with app_module.SessionLocal() as session:
        assert session.get(app_module.Squad, squad_id) is None


def test_alliance_overview_totals_and_timestamp(app_module, client):
    register(client, username="alpha", password="secret")
    login(client, username="alpha", password="secret")
    add_squad(client, "A", 100)
    add_squad(client, "B", 200)
    set_hq(client, 15)
    client.post("/logout", follow_redirects=True)

    register(client, username="bravo", password="secret")
    login(client, username="bravo", password="secret")
    add_squad(client, "C", 300)
    set_hq(client, 25)

    response = client.get("/squads")
    body = response.data.decode()
    assert "alpha" in body
    assert "bravo" in body
    assert body.count(">300<") >= 2
    assert "Updated" in body
    assert ">15<" in body
    assert ">25<" in body


def test_change_password_flow(app_module, client):
    register(client)
    login(client)

    bad_current = client.post(
        "/account/password",
        data={
            "current_password": "wrong",
            "new_password": "new-secret",
            "confirm_password": "new-secret",
        },
        follow_redirects=True,
    )
    assert b"Current password is incorrect." in bad_current.data

    success = client.post(
        "/account/password",
        data={
            "current_password": "secret",
            "new_password": "new-secret",
            "confirm_password": "new-secret",
        },
        follow_redirects=True,
    )
    assert b"Password updated successfully." in success.data

    client.post("/logout", follow_redirects=True)

    failed_old = login(client, password="secret")
    assert b"Invalid username or password." in failed_old.data

    success_new = login(client, password="new-secret")
    assert b"Welcome back!" in success_new.data


def test_default_admin_requires_password_reset(app_module, client):
    response = login_admin(client)
    assert b"You must set a new password" in response.data

    dashboard = client.get("/dashboard", follow_redirects=True)
    assert b"You must set a new password" in dashboard.data

    client.post(
        "/account/password",
        data={
            "current_password": "admin",
            "new_password": "admin-updated",
            "confirm_password": "admin-updated",
        },
        follow_redirects=True,
    )

    final_dashboard = client.get("/dashboard", follow_redirects=True)
    assert b"Add Squad" in final_dashboard.data


def test_admin_can_create_and_promote_user(app_module, client):
    new_admin_password = "secure-pass"
    prepare_admin_session(client, new_admin_password)

    client.post(
        "/admin",
        data={
            "username": "gamma",
            "password": "initial",
            "confirm": "initial",
            "is_admin": "on",
            "require_reset": "on",
        },
        follow_redirects=True,
    )

    with app_module.SessionLocal() as session:
        user = session.execute(select(app_module.User).where(app_module.User.username == "gamma")).scalar_one()
        assert user.is_admin is True
        assert user.password_reset_required is True

    # Demote the new admin and ensure another admin still exists
    with app_module.SessionLocal() as session:
        gamma = session.execute(select(app_module.User).where(app_module.User.username == "gamma")).scalar_one()
        gamma_id = gamma.id

    client.post(
        f"/admin/users/{gamma_id}/role",
        data={"is_admin": "0"},
        follow_redirects=True,
    )

    with app_module.SessionLocal() as session:
        gamma = session.get(app_module.User, gamma_id)
        assert gamma.is_admin is False


def test_admin_manages_squads_for_other_user(app_module, client):
    prepare_admin_session(client, "admin-strong")

    client.post(
        "/admin",
        data={
            "username": "delta",
            "password": "temp123",
            "confirm": "temp123",
            "require_reset": "on",
        },
        follow_redirects=True,
    )

    with app_module.SessionLocal() as session:
        target = session.execute(select(app_module.User).where(app_module.User.username == "delta")).scalar_one()
        target_id = target.id

    client.post(
        f"/admin/users/{target_id}/hq",
        data={"hq_level": "30"},
        follow_redirects=True,
    )

    add_resp = client.post(
        f"/admin/users/{target_id}/squads/add",
        data={"name": "A", "power": "600"},
        follow_redirects=True,
    )
    assert b"Squad added." in add_resp.data

    with app_module.SessionLocal() as session:
        squad = session.execute(select(app_module.Squad).where(app_module.Squad.user_id == target_id)).scalar_one()
        squad_id = squad.id

    update_resp = client.post(
        f"/admin/users/{target_id}/squads/{squad_id}/update",
        data={"name": "B", "power": "800"},
        follow_redirects=True,
    )
    assert b"Squad updated." in update_resp.data

    client.post(
        f"/admin/users/{target_id}/squads/{squad_id}/delete",
        follow_redirects=True,
    )

    with app_module.SessionLocal() as session:
        target = session.get(app_module.User, target_id)
        squads = session.execute(select(app_module.Squad).where(app_module.Squad.user_id == target_id)).scalars().all()
        assert target.hq_level == 30
        assert squads == []

    client.post("/logout", follow_redirects=True)
    user_login = client.post(
        "/login",
        data={"username": "delta", "password": "temp123"},
        follow_redirects=True,
    )
    assert b"You must set a new password" in user_login.data


def test_create_fresh_database_cli(app_module):
    with app_module.SessionLocal() as session:
        session.add(
            app_module.User(
                username="temp-user",
                password_hash=app_module.generate_password_hash("temp"),
            )
        )
        session.commit()

    path = app_module.create_fresh_database()
    assert os.path.exists(path)

    with app_module.SessionLocal() as session:
        users = session.execute(select(app_module.User)).scalars().all()
        assert len(users) == 1
        admin = users[0]
        assert admin.username == "admin"
        assert admin.password_reset_required is True


def test_admin_delete_user_removes_related_data(app_module, client):
    prepare_admin_session(client, "admin-pass")

    client.post(
        "/admin",
        data={
            "username": "epsilon",
            "password": "eps-pass",
            "confirm": "eps-pass",
        },
        follow_redirects=True,
    )

    with app_module.SessionLocal() as session:
        target = session.execute(select(app_module.User).where(app_module.User.username == "epsilon")).scalar_one()
        target_id = target.id

    client.post(
        f"/admin/users/{target_id}/squads/add",
        data={"name": "A", "power": "450"},
        follow_redirects=True,
    )

    delete_resp = client.post(
        f"/admin/users/{target_id}/delete",
        follow_redirects=True,
    )
    assert b"deleted" in delete_resp.data

    with app_module.SessionLocal() as session:
        assert session.get(app_module.User, target_id) is None
        remaining = session.execute(select(app_module.Squad)).scalars().all()
        assert all(s.user_id != target_id for s in remaining)


def test_default_admin_cannot_manage_squads(app_module, client):
    prepare_admin_session(client, "admin-new")

    attempt = client.post(
        "/dashboard",
        data={"name": "A", "power": "100"},
        follow_redirects=True,
    )
    assert b"cannot manage squads" in attempt.data

    hq_attempt = client.post(
        "/account/hq",
        data={"hq_level": "10"},
        follow_redirects=True,
    )
    assert b"cannot set an HQ level" in hq_attempt.data

    with app_module.SessionLocal() as session:
        squads = session.execute(select(app_module.Squad)).scalars().all()
        assert squads == []
        admin_user = session.execute(select(app_module.User).where(app_module.User.username == "admin")).scalar_one()
        assert admin_user.hq_level is None

    overview = client.get("/squads", follow_redirects=True)
    body = overview.data.decode()
    assert "admin" not in body
