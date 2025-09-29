"""Flask application for managing Last War Survival alliance squad slots."""

from __future__ import annotations

import argparse
import datetime as dt
import os
import sys
from functools import wraps
from typing import Optional

from flask import (
    Flask,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, create_engine, inspect, select
from sqlalchemy.engine.url import make_url
from sqlalchemy.orm import Session, declarative_base, relationship, selectinload, sessionmaker
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DEFAULT_DB_PATH = os.path.join(BASE_DIR, "vs_squads.db")
DATABASE_URL = os.environ.get("VS_DATA_DATABASE_URL", f"sqlite:///{DEFAULT_DB_PATH}")
CONNECT_ARGS = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
# Players are restricted to the four canonical squad labels used by the alliance.
ALLOWED_SQUAD_NAMES: tuple[str, ...] = ("A", "B", "C", "D")

engine = create_engine(DATABASE_URL, connect_args=CONNECT_ARGS, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
Base = declarative_base()


class User(Base):
    """Application user who can log in and own up to four squads."""
    __tablename__ = "users"

    id: int = Column(Integer, primary_key=True)
    username: str = Column(String(80), unique=True, nullable=False)
    password_hash: str = Column(String(255), nullable=False)
    is_admin: bool = Column(Boolean, nullable=False, default=False)
    password_reset_required: bool = Column(Boolean, nullable=False, default=False)
    hq_level: Optional[int] = Column(Integer, nullable=True)

    squads = relationship(
        "Squad",
        back_populates="owner",
        cascade="all, delete-orphan",
        order_by="Squad.updated_at.desc()",
    )

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)


class Squad(Base):
    """Named squad slot with a single power value owned by a specific user."""
    __tablename__ = "squads"

    id: int = Column(Integer, primary_key=True)
    name: str = Column(String(120), nullable=False)
    power: int = Column(Integer, nullable=False)
    user_id: int = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    updated_at: dt.datetime = Column(
        DateTime,
        default=dt.datetime.utcnow,
        onupdate=dt.datetime.utcnow,
        nullable=False,
    )

    owner = relationship("User", back_populates="squads")


Base.metadata.create_all(bind=engine)


def ensure_schema() -> None:
    """Perform lightweight migrations required for newer application versions."""

    inspector = inspect(engine)
    user_columns = {column["name"] for column in inspector.get_columns("users")}
    if "hq_level" not in user_columns:
        with engine.begin() as connection:
            connection.exec_driver_sql("ALTER TABLE users ADD COLUMN hq_level INTEGER")
    if "is_admin" not in user_columns:
        with engine.begin() as connection:
            connection.exec_driver_sql("ALTER TABLE users ADD COLUMN is_admin BOOLEAN NOT NULL DEFAULT 0")
    if "password_reset_required" not in user_columns:
        with engine.begin() as connection:
            connection.exec_driver_sql("ALTER TABLE users ADD COLUMN password_reset_required BOOLEAN NOT NULL DEFAULT 0")


ensure_schema()


def ensure_default_admin() -> None:
    """Create a bootstrap admin account if the database is empty."""

    with SessionLocal() as session:
        has_users = session.execute(select(User.id)).first()
        if has_users is None:
            admin = User(
                username="admin",
                password_hash=generate_password_hash("admin"),
                is_admin=True,
                password_reset_required=True,
            )
            session.add(admin)
            session.commit()


def create_fresh_database() -> str:
    """Delete and recreate the SQLite database defined by the environment."""

    url = make_url(DATABASE_URL)
    if url.get_backend_name() != "sqlite":
        raise RuntimeError("create-fresh-db is only supported for sqlite URLs.")

    db_path = url.database
    if not db_path or db_path == ":memory:":
        raise RuntimeError("SQLite database path must be a real file, not in-memory.")

    engine.dispose()
    if os.path.exists(db_path):
        os.remove(db_path)

    Base.metadata.create_all(bind=engine)
    ensure_schema()
    ensure_default_admin()
    return db_path


ensure_default_admin()

app = Flask(
    __name__,
    template_folder=os.path.join(BASE_DIR, "templates"),
    static_folder=os.path.join(BASE_DIR, "static"),
)
app.secret_key = os.environ.get("VS_DATA_SECRET_KEY", "change-this-secret")


def get_db() -> Session:
    """Return a SQLAlchemy session stored on the request context."""
    if "db" not in g:
        g.db = SessionLocal()
    return g.db


@app.teardown_appcontext
def shutdown_session(exception: Optional[BaseException]) -> None:
    """Commit or roll back the session at the end of the request lifecycle."""
    db: Optional[Session] = g.pop("db", None)
    if db is not None:
        if exception:
            db.rollback()
        else:
            db.commit()
        db.close()


@app.before_request
def load_logged_in_user() -> None:
    """Fetch the current user from the session and attach it to ``g``."""
    user_id = session.get("user_id")
    g.user = None
    if user_id is not None:
        db = get_db()
        g.user = db.get(User, user_id)


def login_required(view):
    """Decorator that forces authentication before accessing a view."""
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if g.user is None:
            flash("Please log in to continue.", "warning")
            return redirect(url_for("login"))
        protected_endpoints = {"change_password", "logout", "static"}
        if (
            g.user.password_reset_required
            and request.endpoint not in protected_endpoints
            and not (request.endpoint and request.endpoint.startswith("static"))
        ):
            flash("You must set a new password before continuing.", "warning")
            return redirect(url_for("change_password"))
        return view(*args, **kwargs)

    return wrapped_view


def admin_required(view):
    """Decorator that restricts access to administrator users."""

    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if g.user is None:
            flash("Please log in to continue.", "warning")
            return redirect(url_for("login"))
        if not g.user.is_admin:
            flash("Administrator access required.", "danger")
            return redirect(url_for("dashboard"))
        return view(*args, **kwargs)

    return wrapped_view


@app.get("/")
def index():
    """Redirect visitors to either the dashboard or login page."""
    if g.user is None:
        return redirect(url_for("login"))
    return redirect(url_for("dashboard"))


@app.route("/register", methods=["GET", "POST"])
def register():
    """Allow a new player to sign up for squad tracking access."""
    if g.user is not None:
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")

        error: Optional[str] = None
        if not username:
            error = "Username is required."
        elif not password:
            error = "Password is required."
        elif password != confirm:
            error = "Passwords do not match."

        db = get_db()
        if error is None:
            existing = db.execute(select(User).where(User.username == username)).scalar_one_or_none()
            if existing is not None:
                error = "Username is already taken."

        if error is None:
            user = User(username=username, password_hash=generate_password_hash(password))
            db.add(user)
            db.commit()
            flash("Account created. Please log in.", "success")
            return redirect(url_for("login"))

        flash(error, "danger")

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    """Authenticate an existing user and store their identifier in the session."""
    if g.user is not None:
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        db = get_db()
        user = db.execute(select(User).where(User.username == username)).scalar_one_or_none()

        if user is None or not user.check_password(password):
            flash("Invalid username or password.", "danger")
        else:
            session.clear()
            session["user_id"] = user.id
            if user.password_reset_required:
                flash("You must set a new password before continuing.", "warning")
                return redirect(url_for("change_password"))
            flash("Welcome back!", "success")
            return redirect(url_for("dashboard"))

    return render_template("login.html")


@app.post("/logout")
@login_required
def logout():
    """Clear the logged-in session for the current user."""
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("login"))


@app.route("/account/password", methods=["GET", "POST"])
@login_required
def change_password():
    """Allow the active user to change their password after verifying credentials."""
    if request.method == "POST":
        current_password = request.form.get("current_password", "")
        new_password = request.form.get("new_password", "")
        confirm_password = request.form.get("confirm_password", "")

        if not current_password:
            flash("Current password is required.", "danger")
        elif not g.user.check_password(current_password):
            flash("Current password is incorrect.", "danger")
        elif not new_password:
            flash("New password cannot be empty.", "danger")
        elif new_password != confirm_password:
            flash("New passwords do not match.", "danger")
        else:
            db = get_db()
            g.user.password_hash = generate_password_hash(new_password)
            g.user.password_reset_required = False
            db.add(g.user)
            db.commit()
            flash("Password updated successfully.", "success")
            return redirect(url_for("dashboard"))

    return render_template("change_password.html")


@app.post("/account/hq")
@login_required
def update_hq_level():
    """Persist a player's HQ level while enforcing valid bounds."""
    if g.user.username == "admin":
        flash("The default admin account cannot set an HQ level.", "warning")
        return redirect(url_for("dashboard"))

    selected_level = request.form.get("hq_level", "").strip()

    if not selected_level:
        flash("HQ level is required.", "danger")
    elif not selected_level.isdigit():
        flash("HQ level must be a number.", "danger")
    else:
        level = int(selected_level)
        if level < 1 or level > 35:
            flash("HQ level must be between 1 and 35.", "danger")
        else:
            db = get_db()
            g.user.hq_level = level
            db.add(g.user)
            db.commit()
            flash("HQ level updated.", "success")

    return redirect(url_for("dashboard"))


@app.route("/admin", methods=["GET", "POST"])
@login_required
@admin_required
def admin_index():
    """Central administration panel for managing users."""

    db = get_db()
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")
        is_admin = request.form.get("is_admin") == "on"
        require_reset = request.form.get("require_reset") is not None

        error: Optional[str] = None
        if not username:
            error = "Username is required."
        elif not password:
            error = "Password is required."
        elif password != confirm:
            error = "Passwords do not match."
        else:
            existing = db.execute(select(User).where(User.username == username)).scalar_one_or_none()
            if existing is not None:
                error = "Username is already taken."

        if error is None:
            user = User(
                username=username,
                password_hash=generate_password_hash(password),
                is_admin=is_admin,
                password_reset_required=require_reset,
            )
            db.add(user)
            db.commit()
            flash(f"User {username} created.", "success")
            return redirect(url_for("admin_index"))

        flash(error, "danger")

    users = db.execute(select(User).order_by(User.username.asc())).scalars().all()
    return render_template("admin/index.html", users=users)


@app.post("/admin/users/<int:user_id>/password")
@login_required
@admin_required
def admin_set_password(user_id: int):
    """Allow admins to reset another user's password."""

    db = get_db()
    target = db.get(User, user_id)
    if target is None:
        flash("User not found.", "danger")
        return redirect(url_for("admin_index"))

    new_password = request.form.get("password", "")
    confirm_password = request.form.get("confirm", "")
    require_reset = request.form.get("require_reset") is not None

    if not new_password:
        flash("Password is required.", "danger")
    elif new_password != confirm_password:
        flash("Passwords do not match.", "danger")
    else:
        target.password_hash = generate_password_hash(new_password)
        target.password_reset_required = require_reset
        db.add(target)
        db.commit()
        flash(f"Password updated for {target.username}.", "success")

    return redirect(url_for("admin_index"))


@app.post("/admin/users/<int:user_id>/role")
@login_required
@admin_required
def admin_set_role(user_id: int):
    """Toggle administrator status for a user."""

    db = get_db()
    target = db.get(User, user_id)
    if target is None:
        flash("User not found.", "danger")
        return redirect(url_for("admin_index"))

    make_admin = request.form.get("is_admin") == "1"
    if not make_admin and target.is_admin:
        other_admin_exists = db.execute(
            select(User.id).where(User.is_admin.is_(True), User.id != target.id)
        ).first()
        if other_admin_exists is None:
            flash("At least one admin must remain.", "warning")
            return redirect(url_for("admin_index"))

    target.is_admin = make_admin
    db.add(target)
    db.commit()
    access_label = "admin" if make_admin else "standard"
    flash(f"{target.username} now has {access_label} access.", "success")
    return redirect(url_for("admin_index"))


@app.post("/admin/users/<int:user_id>/hq")
@login_required
@admin_required
def admin_update_hq(user_id: int):
    """Update the HQ level for another user."""

    db = get_db()
    target = db.get(User, user_id)
    if target is None:
        flash("User not found.", "danger")
        return redirect(url_for("admin_index"))
    if target.username == "admin":
        flash("The default admin account cannot set an HQ level.", "warning")
        return redirect(url_for("admin_index"))

    selected_level = request.form.get("hq_level", "").strip()
    if not selected_level:
        flash("HQ level is required.", "danger")
    elif not selected_level.isdigit():
        flash("HQ level must be a number.", "danger")
    else:
        level = int(selected_level)
        if 1 <= level <= 35:
            target.hq_level = level
            db.add(target)
            db.commit()
            flash(f"HQ level updated for {target.username}.", "success")
        else:
            flash("HQ level must be between 1 and 35.", "danger")

    return redirect(url_for("admin_manage_user", user_id=user_id))


@app.post("/admin/users/<int:user_id>/delete")
@login_required
@admin_required
def admin_delete_user(user_id: int):
    """Remove a user and all related squad data."""

    if user_id == g.user.id:
        flash("You cannot delete your own account while logged in.", "warning")
        return redirect(url_for("admin_index"))

    db = get_db()
    target = db.get(User, user_id)
    if target is None:
        flash("User not found.", "danger")
        return redirect(url_for("admin_index"))

    if target.is_admin:
        other_admin_exists = db.execute(
            select(User.id).where(User.is_admin.is_(True), User.id != target.id)
        ).first()
        if other_admin_exists is None:
            flash("At least one admin must remain.", "warning")
            return redirect(url_for("admin_index"))

    db.delete(target)
    db.commit()
    flash(f"User {target.username} and their squads were deleted.", "info")
    return redirect(url_for("admin_index"))


@app.route("/admin/users/<int:user_id>")
@login_required
@admin_required
def admin_manage_user(user_id: int):
    """Detailed management view for a specific user's squads."""

    db = get_db()
    target = db.get(User, user_id)
    if target is None:
        flash("User not found.", "danger")
        return redirect(url_for("admin_index"))

    squads = (
        db.execute(select(Squad).where(Squad.user_id == target.id).order_by(Squad.updated_at.desc()))
        .scalars()
        .all()
    )
    owned_names = {squad.name for squad in squads}
    available_names = [name for name in ALLOWED_SQUAD_NAMES if name not in owned_names]

    return render_template(
        "admin/manage_user.html",
        target=target,
        squads=squads,
        allowed_names=ALLOWED_SQUAD_NAMES,
        available_names=available_names,
        hq_choices=tuple(range(1, 36)),
    )


@app.post("/admin/users/<int:user_id>/squads/add")
@login_required
@admin_required
def admin_add_squad(user_id: int):
    """Create a new squad for another user."""

    db = get_db()
    target = db.get(User, user_id)
    if target is None:
        flash("User not found.", "danger")
        return redirect(url_for("admin_index"))

    squad_name = request.form.get("name", "").strip()
    power_value = request.form.get("power", "").strip()

    squads = db.execute(select(Squad).where(Squad.user_id == target.id)).scalars().all()
    owned_names = {squad.name for squad in squads}

    if len(squads) >= len(ALLOWED_SQUAD_NAMES):
        flash("This user already has the maximum of four squads.", "warning")
    elif squad_name not in ALLOWED_SQUAD_NAMES:
        flash("Squad must be one of A, B, C, or D.", "danger")
    elif squad_name in owned_names:
        flash("A squad with that designation already exists for this user.", "danger")
    elif not power_value.isdigit():
        flash("Power must be a whole number.", "danger")
    else:
        squad = Squad(name=squad_name, power=int(power_value), owner=target)
        db.add(squad)
        db.commit()
        flash("Squad added.", "success")

    return redirect(url_for("admin_manage_user", user_id=user_id))


@app.post("/admin/users/<int:user_id>/squads/<int:squad_id>/update")
@login_required
@admin_required
def admin_update_squad(user_id: int, squad_id: int):
    """Update an existing squad for another user."""

    db = get_db()
    target = db.get(User, user_id)
    squad = db.get(Squad, squad_id)
    if target is None or squad is None or squad.user_id != target.id:
        flash("Squad not found.", "danger")
        return redirect(url_for("admin_manage_user", user_id=user_id))

    squad_name = request.form.get("name", "").strip()
    power_value = request.form.get("power", "").strip()

    if not squad_name:
        flash("Squad name is required.", "danger")
    elif squad_name not in ALLOWED_SQUAD_NAMES:
        flash("Squad must be one of A, B, C, or D.", "danger")
    elif not power_value.isdigit():
        flash("Power must be a whole number.", "danger")
    else:
        conflict = db.execute(
            select(Squad)
            .where(Squad.user_id == target.id, Squad.name == squad_name, Squad.id != squad_id)
        ).scalar_one_or_none()
        if conflict:
            flash("A squad with that designation already exists for this user.", "danger")
        else:
            squad.name = squad_name
            squad.power = int(power_value)
            db.add(squad)
            db.commit()
            flash("Squad updated.", "success")

    return redirect(url_for("admin_manage_user", user_id=user_id))


@app.post("/admin/users/<int:user_id>/squads/<int:squad_id>/delete")
@login_required
@admin_required
def admin_delete_squad(user_id: int, squad_id: int):
    """Delete a squad belonging to another user."""

    db = get_db()
    target = db.get(User, user_id)
    squad = db.get(Squad, squad_id)
    if target is None or squad is None or squad.user_id != target.id:
        flash("Squad not found.", "danger")
    else:
        db.delete(squad)
        db.commit()
        flash("Squad removed.", "info")

    return redirect(url_for("admin_manage_user", user_id=user_id))


@app.route("/dashboard", methods=["GET", "POST"])
@login_required
def dashboard():
    """Display personal squads and provide a form to claim remaining slots."""
    db = get_db()
    is_system_admin = g.user.username == "admin"
    squads = (
        db.execute(
            select(Squad).where(Squad.user_id == g.user.id).order_by(Squad.updated_at.desc())
        )
        .scalars()
        .all()
    )
    # Track the letters already claimed so we can enforce the four-squad limit.
    owned_names = {squad.name for squad in squads}

    if request.method == "POST":
        if is_system_admin:
            flash("The default admin account cannot manage squads. Create a member account instead.", "warning")
            return redirect(url_for("dashboard"))
        squad_name = request.form.get("name", "").strip()
        power_value = request.form.get("power", "").strip()
        if len(squads) >= len(ALLOWED_SQUAD_NAMES):
            flash("You already have the maximum of four squads.", "warning")
        elif squad_name not in ALLOWED_SQUAD_NAMES:
            flash("Squad must be one of A, B, C, or D.", "danger")
        elif squad_name in owned_names:
            flash("You already have a squad with that designation.", "danger")
        elif not power_value.isdigit():
            flash("Power must be a whole number.", "danger")
        else:
            squad = Squad(name=squad_name, power=int(power_value), owner=g.user)
            db.add(squad)
            db.commit()
            flash("Squad added.", "success")
            return redirect(url_for("dashboard"))

    # Build the drop-down list of unused labels for the add-squad form.
    available_names = [name for name in ALLOWED_SQUAD_NAMES if name not in owned_names]
    return render_template(
        "dashboard.html",
        squads=squads,
        allowed_names=ALLOWED_SQUAD_NAMES,
        available_names=available_names,
        hq_level=g.user.hq_level,
        hq_choices=tuple(range(1, 36)),
        allow_squad_management=not is_system_admin,
        allow_hq_management=not is_system_admin,
    )


@app.post("/squads/<int:squad_id>/update")
@login_required
def update_squad(squad_id: int):
    """Persist edits to an existing squad while respecting naming constraints."""
    db = get_db()
    squad = db.get(Squad, squad_id)
    if squad is None or (squad.user_id != g.user.id and not g.user.is_admin):
        flash("Squad not found.", "danger")
        return redirect(url_for("dashboard"))

    squad_name = request.form.get("name", "").strip()
    power_value = request.form.get("power", "").strip()
    owner_id = squad.user_id if squad else None

    if not squad_name:
        flash("Squad name is required.", "danger")
    elif squad_name not in ALLOWED_SQUAD_NAMES:
        flash("Squad must be one of A, B, C, or D.", "danger")
    elif not power_value.isdigit():
        flash("Power must be a whole number.", "danger")
    else:
        conflict = db.execute(
            select(Squad)
            .where(Squad.user_id == owner_id, Squad.name == squad_name, Squad.id != squad_id)
        ).scalar_one_or_none()
        if conflict:
            flash("You already have a squad with that designation.", "danger")
        else:
            squad.name = squad_name
            squad.power = int(power_value)
            db.add(squad)
            db.commit()
            flash("Squad updated.", "success")

    return redirect(url_for("dashboard"))


@app.post("/squads/<int:squad_id>/delete")
@login_required
def delete_squad(squad_id: int):
    """Remove a squad slot, freeing the associated letter for reuse."""
    db = get_db()
    squad = db.get(Squad, squad_id)
    if squad is None or (squad.user_id != g.user.id and not g.user.is_admin):
        flash("Squad not found.", "danger")
    else:
        db.delete(squad)
        db.commit()
        flash("Squad removed.", "info")

    return redirect(url_for("dashboard"))


@app.get("/squads")
@login_required
def squad_directory():
    """Show every member's squads so the alliance can review total strength."""
    db = get_db()
    users = (
        db.execute(select(User).options(selectinload(User.squads)).order_by(User.username.asc()))
        .scalars()
        .all()
    )

    directory = []
    for user in users:
        if user.username == "admin":
            continue
        # Prepare the four squad slots in a deterministic order for template rendering.
        slots = {name: None for name in ALLOWED_SQUAD_NAMES}
        most_recent: Optional[dt.datetime] = None
        for squad in user.squads:
            if squad.name in slots:
                slots[squad.name] = squad
                if most_recent is None or squad.updated_at > most_recent:
                    most_recent = squad.updated_at
        total_power = sum(s.power for s in slots.values() if s is not None)
        directory.append(
            {
                "user": user,
                "slots": slots,
                "total": total_power,
                "hq_level": user.hq_level,
                "updated": most_recent,
            }
        )

    return render_template("squads.html", directory=directory, allowed_names=ALLOWED_SQUAD_NAMES)


def cli(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Alliance Squad Tracker utilities")
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("serve", help="Run the development web server")
    subparsers.add_parser("init-db", help="Create a fresh SQLite database and seed admin user")

    args = parser.parse_args(argv)
    command = args.command or "serve"

    if command == "serve":
        app.run(debug=True)
    elif command == "init-db":
        try:
            path = create_fresh_database()
        except RuntimeError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            sys.exit(1)
        else:
            print(f"Created fresh SQLite database at {path}")
    else:
        parser.print_help()


if __name__ == "__main__":
    cli()
