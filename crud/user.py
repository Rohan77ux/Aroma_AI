import uuid
from sqlalchemy.orm import Session
from models.user import User
import bcrypt


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return len(plain_password.encode()) <= 72 and bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))


def get_password_hash(password: str) -> str:
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")


def get_user_by_email(db: Session, email: str) -> User | None:
    return db.query(User).filter(User.email == email.strip().lower()).first()


def create_user(db: Session, email: str, password: str) -> User:
    hashed = get_password_hash(password)
    user = User(
        id=str(uuid.uuid4()),
        email=email.strip().lower(),
        hashed_password=hashed,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user
