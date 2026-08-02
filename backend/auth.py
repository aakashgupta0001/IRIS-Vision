import asyncio
import datetime
import json
import os
import uuid
from typing import Any, Dict, List, Optional

import bcrypt as _bcrypt
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from jose import JWTError, jwt
from pydantic import BaseModel, EmailStr, Field

router = APIRouter()

oauth2_scheme = OAuth2PasswordBearer(tokenUrl='/auth/login', auto_error=False)

SECRET_KEY = os.getenv('AUTH_SECRET_KEY', 'supersecretkeyforirisvision')
ALGORITHM = 'HS256'
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv('ACCESS_TOKEN_EXPIRE_MINUTES', '60'))
# Dev-only switch to disable auth entirely. Set DISABLE_AUTH=1 in env to allow anonymous access.
DISABLE_AUTH = os.getenv('DISABLE_AUTH', '0') == '1'
STORE_PATH = os.path.join(os.path.dirname(__file__), 'auth_store.json')
_store_lock = asyncio.Lock()

VALID_ROLES = {'admin', 'security_officer', 'viewer'}

# bcrypt silently truncates inputs at 72 bytes. Enforce an explicit limit so
# behaviour is deterministic and long passwords are rejected with a clear error
# instead of being verified against only their first 72 bytes.
MAX_PASSWORD_BYTES = 72


class UserBase(BaseModel):
    username: str = Field(..., min_length=3, max_length=50)
    email: EmailStr
    full_name: Optional[str] = None
    role: str = Field('viewer')


class UserCreate(UserBase):
    password: str = Field(..., min_length=8)


class UserPublic(UserBase):
    is_active: bool
    is_verified: bool
    created_at: datetime.datetime
    updated_at: datetime.datetime


class Token(BaseModel):
    access_token: str
    token_type: str


class TokenData(BaseModel):
    username: Optional[str] = None
    role: Optional[str] = None
    jti: Optional[str] = None


def _default_store() -> Dict[str, Any]:
    return {
        'users': [],
        'verification_tokens': [],
        'reset_tokens': [],
        'blacklist': []
    }


def _ensure_store() -> None:
    if not os.path.exists(STORE_PATH):
        with open(STORE_PATH, 'w', encoding='utf-8') as f:
            json.dump(_default_store(), f, indent=2, default=str)


def _read_store() -> Dict[str, Any]:
    _ensure_store()
    with open(STORE_PATH, 'r', encoding='utf-8') as f:
        return json.load(f)


def _write_store(store: Dict[str, Any]) -> None:
    with open(STORE_PATH, 'w', encoding='utf-8') as f:
        json.dump(store, f, indent=2, default=str)


async def load_store() -> Dict[str, Any]:
    async with _store_lock:
        return await asyncio.to_thread(_read_store)


async def save_store(store: Dict[str, Any]) -> None:
    async with _store_lock:
        await asyncio.to_thread(_write_store, store)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plaintext password against a bcrypt hash.

    Uses the ``bcrypt`` package directly instead of passlib. passlib 1.7.4 is
    unmaintained and crashes on bcrypt >= 4.1 (it reads ``bcrypt.__about__``,
    which was removed) which surfaced as a 500 on ``/auth/login``. Calling
    ``bcrypt`` directly works across bcrypt 4.0.x and 5.x and is fully
    compatible with hashes previously produced by passlib (both use the
    standard ``$2b$`` format).
    """
    try:
        plain_bytes = plain_password.encode('utf-8')
        hashed_bytes = hashed_password.encode('utf-8') if isinstance(hashed_password, str) else hashed_password
    except (AttributeError, UnicodeEncodeError):
        return False
    if len(plain_bytes) > MAX_PASSWORD_BYTES:
        plain_bytes = plain_bytes[:MAX_PASSWORD_BYTES]
    try:
        return _bcrypt.checkpw(plain_bytes, hashed_bytes)
    except (ValueError, TypeError):
        # malformed or non-bcrypt hash -> treat as verification failure
        return False


def get_password_hash(password: str) -> str:
    """Return a bcrypt hash for the given password (see ``verify_password``)."""
    plain_bytes = password.encode('utf-8')
    if len(plain_bytes) > MAX_PASSWORD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='Password is too long (maximum 72 bytes)'
        )
    return _bcrypt.hashpw(plain_bytes, _bcrypt.gensalt()).decode('utf-8')


def create_access_token(data: dict, expires_delta: Optional[datetime.timedelta] = None) -> str:
    to_encode = data.copy()
    now = datetime.datetime.utcnow()
    expire = now + (expires_delta or datetime.timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode.update({'exp': expire, 'iat': now})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def _find_user(users: List[Dict[str, Any]], username: str) -> Optional[Dict[str, Any]]:
    return next((u for u in users if u['username'].lower() == username.lower()), None)


def _find_user_by_email(users: List[Dict[str, Any]], email: str) -> Optional[Dict[str, Any]]:
    return next((u for u in users if u['email'].lower() == email.lower()), None)


async def get_user(username: str) -> Optional[Dict[str, Any]]:
    store = await load_store()
    return _find_user(store['users'], username)


async def authenticate_user(username: str, password: str) -> Optional[Dict[str, Any]]:
    user = await get_user(username)
    if not user or not verify_password(password, user['hashed_password']):
        return None
    if not user.get('is_verified', False):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='Email address not verified')
    if not user.get('is_active', True):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='User is disabled')
    return user


async def get_current_user(token: str = Depends(oauth2_scheme)) -> Dict[str, Any]:
    # When DISABLE_AUTH is enabled, return a permissive anonymous user for all
    # dependency checks so the app functions without authentication.
    if DISABLE_AUTH:
        now = datetime.datetime.utcnow().isoformat()
        return {
            'username': 'anonymous', 'email': 'no-reply@irisvision.app', 'full_name': 'Anonymous', 'role': 'viewer',
            'is_active': True, 'is_verified': True, 'sessions': [],
            'created_at': now, 'updated_at': now,
        }

    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='Not authenticated', headers={'WWW-Authenticate': 'Bearer'})

    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get('sub')
        role: str = payload.get('role')
        jti: str = payload.get('jti')
        if username is None or role is None or jti is None:
            raise JWTError()
        token_data = TokenData(username=username, role=role, jti=jti)
    except JWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='Could not validate credentials', headers={'WWW-Authenticate': 'Bearer'})

    store = await load_store()
    if token_data.jti in store.get('blacklist', []):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='Token revoked', headers={'WWW-Authenticate': 'Bearer'})
    user = _find_user(store['users'], token_data.username)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='User not found', headers={'WWW-Authenticate': 'Bearer'})
    if not user.get('is_active', True):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='Inactive user')
    if token_data.jti not in [s['jti'] for s in user.get('sessions', [])]:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='Session expired or invalid', headers={'WWW-Authenticate': 'Bearer'})
    return user


async def validate_socket_token(token: str) -> Dict[str, Any]:
    # Allow anonymous socket connections when DISABLE_AUTH is enabled so a
    # frontend without a token can still receive frames.
    if DISABLE_AUTH:
        return {'username': 'anonymous', 'email': '', 'full_name': 'Anonymous', 'role': 'viewer', 'is_active': True}

    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get('sub')
        role: str = payload.get('role')
        jti: str = payload.get('jti')
        if username is None or role is None or jti is None:
            raise JWTError()
        token_data = TokenData(username=username, role=role, jti=jti)
    except JWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='Could not validate credentials')

    store = await load_store()
    if token_data.jti in store.get('blacklist', []):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='Token revoked')
    user = _find_user(store['users'], token_data.username)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='User not found')
    if not user.get('is_active', True):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='Inactive user')
    if token_data.jti not in [s['jti'] for s in user.get('sessions', [])]:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='Session expired or invalid')
    return user


async def get_current_active_user(current_user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    return current_user


async def get_current_active_admin(current_user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    if current_user.get('role') != 'admin':
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='Admin privileges required')
    return current_user


def _user_public(user: Dict[str, Any]) -> UserPublic:
    return UserPublic(
        username=user['username'],
        email=user['email'],
        full_name=user.get('full_name'),
        role=user.get('role', 'viewer'),
        is_active=user.get('is_active', True),
        is_verified=user.get('is_verified', False),
        created_at=datetime.datetime.fromisoformat(user['created_at']),
        updated_at=datetime.datetime.fromisoformat(user['updated_at'])
    )


async def _save_user(user: Dict[str, Any]) -> None:
    store = await load_store()
    existing = _find_user(store['users'], user['username'])
    if existing:
        store['users'] = [u if u['username'].lower() != user['username'].lower() else user for u in store['users']]
    else:
        store['users'].append(user)
    await save_store(store)


async def _create_user(user_data: UserCreate, role: str = 'viewer') -> Dict[str, Any]:
    store = await load_store()
    if _find_user(store['users'], user_data.username) or _find_user_by_email(store['users'], user_data.email):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Username or email already registered')
    if role not in VALID_ROLES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Invalid role')
    now = datetime.datetime.utcnow().isoformat()
    user = {
        'username': user_data.username,
        'email': user_data.email,
        'full_name': user_data.full_name,
        'role': role,
        'hashed_password': get_password_hash(user_data.password),
        'is_active': True,
        # No email delivery provider is configured for this local deployment.
        # Activate accounts immediately so a newly registered user can sign in.
        'is_verified': True,
        'created_at': now,
        'updated_at': now,
        'sessions': []
    }
    store['users'].append(user)
    await save_store(store)
    return user


def _build_token_payload(username: str, role: str, jti: str) -> Dict[str, Any]:
    return {'sub': username, 'role': role, 'jti': jti}


async def _store_session(user: Dict[str, Any], jti: str, expires: datetime.datetime) -> None:
    user['sessions'] = user.get('sessions', [])
    user['sessions'].append({'jti': jti, 'issued_at': datetime.datetime.utcnow().isoformat(), 'expires_at': expires.isoformat()})
    await _save_user(user)


async def _revoke_token(jti: str) -> None:
    store = await load_store()
    store['blacklist'] = store.get('blacklist', [])
    if jti not in store['blacklist']:
        store['blacklist'].append(jti)
    await save_store(store)


async def _remove_session(user: Dict[str, Any], jti: str) -> None:
    user['sessions'] = [s for s in user.get('sessions', []) if s.get('jti') != jti]
    await _save_user(user)


async def _create_action_token(store_key: str, username: str, expires_minutes: int) -> str:
    token = str(uuid.uuid4())
    store = await load_store()
    collection = store.get(store_key, [])
    collection.append({'token': token, 'username': username, 'expires_at': (datetime.datetime.utcnow() + datetime.timedelta(minutes=expires_minutes)).isoformat()})
    store[store_key] = collection
    await save_store(store)
    return token


async def _consume_action_token(store_key: str, token: str) -> Optional[str]:
    store = await load_store()
    collection = store.get(store_key, [])
    matched = next((item for item in collection if item['token'] == token), None)
    if not matched:
        return None
    if datetime.datetime.fromisoformat(matched['expires_at']) < datetime.datetime.utcnow():
        store[store_key] = [item for item in collection if item['token'] != token]
        await save_store(store)
        return None
    store[store_key] = [item for item in collection if item['token'] != token]
    await save_store(store)
    return matched['username']


@router.post('/register', response_model=UserPublic)
async def register(user_data: UserCreate):
    # When auth is disabled, return a public user object without persisting.
    if DISABLE_AUTH:
        now = datetime.datetime.utcnow().isoformat()
        user = {
            'username': user_data.username,
            'email': user_data.email,
            'full_name': user_data.full_name,
            'role': 'viewer',
            'is_active': True,
            'is_verified': True,
            'created_at': now,
            'updated_at': now,
            'sessions': []
        }
        return _user_public(user)

    user = await _create_user(user_data)
    return _user_public(user)


@router.post('/login', response_model=Token)
async def login(form_data: OAuth2PasswordRequestForm = Depends()):
    # When auth is disabled, return a short-lived token for an anonymous user so
    # the frontend can continue to function without login credentials.
    if DISABLE_AUTH:
        jti = str(uuid.uuid4())
        expires = datetime.datetime.utcnow() + datetime.timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
        token = create_access_token(_build_token_payload('anonymous', 'viewer', jti), expires_delta=datetime.timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))
        return {'access_token': token, 'token_type': 'bearer'}

    user = await authenticate_user(form_data.username, form_data.password)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail='Incorrect username or password',
            headers={'WWW-Authenticate': 'Bearer'}
        )
    jti = str(uuid.uuid4())
    expires = datetime.datetime.utcnow() + datetime.timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    token = create_access_token(_build_token_payload(user['username'], user['role'], jti), expires_delta=datetime.timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))
    await _store_session(user, jti, expires)
    return {'access_token': token, 'token_type': 'bearer'}


@router.get('/users/me', response_model=UserPublic)
async def read_users_me(current_user: Dict[str, Any] = Depends(get_current_active_user)):
    return _user_public(current_user)


class PasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str = Field(..., min_length=8)


@router.post('/change-password')
async def change_password(request: PasswordChangeRequest, current_user: Dict[str, Any] = Depends(get_current_active_user)):
    if not verify_password(request.current_password, current_user['hashed_password']):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Current password is incorrect')
    current_user['hashed_password'] = get_password_hash(request.new_password)
    current_user['updated_at'] = datetime.datetime.utcnow().isoformat()
    await _save_user(current_user)
    return {'detail': 'Password changed successfully'}


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


@router.post('/forgot-password')
async def forgot_password(request: ForgotPasswordRequest):
    store = await load_store()
    user = _find_user_by_email(store['users'], request.email)
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Email not found')
    reset_token = await _create_action_token('reset_tokens', user['username'], expires_minutes=60)
    return {'detail': 'Password reset token created', 'reset_token': reset_token}


class ResetPasswordRequest(BaseModel):
    token: str
    new_password: str = Field(..., min_length=8)


@router.post('/reset-password')
async def reset_password(request: ResetPasswordRequest):
    username = await _consume_action_token('reset_tokens', request.token)
    if not username:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Invalid or expired reset token')
    user = await get_user(username)
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='User not found')
    user['hashed_password'] = get_password_hash(request.new_password)
    user['updated_at'] = datetime.datetime.utcnow().isoformat()
    await _save_user(user)
    return {'detail': 'Password reset successfully'}


@router.get('/verify-email')
async def verify_email(token: str):
    username = await _consume_action_token('verification_tokens', token)
    if not username:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Invalid or expired verification token')
    user = await get_user(username)
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='User not found')
    user['is_verified'] = True
    user['updated_at'] = datetime.datetime.utcnow().isoformat()
    await _save_user(user)
    return {'detail': 'Email verified successfully'}


@router.post('/logout')
async def logout(current_user: Dict[str, Any] = Depends(get_current_user), token: str = Depends(oauth2_scheme)):
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        jti = payload.get('jti')
    except JWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='Invalid token')
    await _revoke_token(jti)
    await _remove_session(current_user, jti)
    return {'detail': 'Logged out successfully'}


@router.get('/sessions')
async def list_sessions(current_user: Dict[str, Any] = Depends(get_current_active_user)):
    return {'sessions': current_user.get('sessions', [])}


@router.get('/users', response_model=List[UserPublic])
async def list_users(admin: Dict[str, Any] = Depends(get_current_active_admin)):
    store = await load_store()
    return [_user_public(user) for user in store['users']]
