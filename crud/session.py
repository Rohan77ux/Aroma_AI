import re
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from models.session import Session


def create_session(db, session_id, user_id):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", session_id):
        raise HTTPException(422, "Invalid session")
    session = db.get(Session, session_id)
    if not session:
        session = Session(id=session_id, user_id=user_id, title="New Chat")
        db.add(session)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            session = db.get(Session, session_id)
    if not session or session.user_id != user_id:
        raise HTTPException(403, "Session unavailable")
    return session


def get_sessions(db, user_id):
    return (
        db.query(Session)
        .filter_by(user_id=user_id)
        .order_by(Session.created_at.desc())
        .all()
    )
