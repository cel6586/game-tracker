from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.igdb import IGDBError, game_query
from app.models import Game, User
from app.schemas import GameCreate, GameList, GameOutput, GameSummary, GameUpdate
from app.security import get_current_user

router = APIRouter(prefix="/games", tags=["games"])


def get_user_game(game_id: int, user: User, db: Session):
    """Finds a game that belongs to a user.

    Args:
        game_id: ID of the game.
        user: Owner of the game.
        db: Database session.

    Returns:
        The game, or None if the user has no game with this ID.
    """
    # filtering on user_id means someone elses game just looks like it doesnt exist
    return db.scalars(
        select(Game).where(Game.id == game_id, Game.user_id == user.id)).first()

def not_found():
    """Builds the game not found error.

    Returns:
        A 404 HTTPException for the caller to raise.
    """
    return HTTPException(status_code=404, detail="Game not found")

@router.get("/", response_model=GameList)
def list_games(search: str | None = None, platform: str | None = None,
               status: str | None = None, released: bool | None = None,
               favorite: bool | None = None,
               sort: Literal["title", "released"] = "title",
               user: User = Depends(get_current_user),
               db: Session = Depends(get_db)):
    """Lists the current user's games.

    Args:
        search: Text to look for in the title.
        platform: Only games on this platform.
        status: Only games with this status.
        released: If true, only games already released.
        favorite: If true, only favorite games.
        sort: Order by "title" or "released".
        user: The logged in user.
        db: Database session.

    Returns:
        The matching games.
    """
    query = select(Game).where(Game.user_id == user.id)
    if search:
        # ilike is a case insensitive LIKE, the % lets it match anywhere in the title
        query = query.where(Game.title.ilike(f"%{search}%"))
    if platform:
        query = query.where(Game.platform == platform)
    if status:
        query = query.where(Game.status == status)
    # released only keeps games with a date that has already passed
    if released:
        query = query.where(Game.release_date <= date.today())
    if favorite:
        query = query.where(Game.favorite == favorite)

    # no release date goes last, title and id break ties so the order stays stable
    if sort == "released":
        query =query.order_by(Game.release_date.asc().nulls_last(), Game.title, Game.id)
    else:
        query = query.order_by(Game.title, Game.id)

    games = db.scalars(query).all()
    return {"games": games}

@router.post("/", response_model=GameOutput, status_code=201)
def create_game(data: GameCreate, user: User = Depends(get_current_user),
                db: Session = Depends(get_db)):
    """Adds a game to the current user's list.

    Args:
        data: Details of the new game.
        user: The logged in user.
        db: Database session.

    Returns:
        The new game.

    Raises:
        HTTPException: 409 if already added for this system.
    """
    game = Game(**data.model_dump(), user_id=user.id)
    db.add(game)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409, detail="You already added this game for this system")
    db.refresh(game)
    return game

@router.get("/summary", response_model=GameSummary)
def game_summary(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Counts the current user's games.

    Args:
        user: The logged in user.
        db: Database session.

    Returns:
        The total, and counts by platform and by status.
    """
    game_count = db.scalar(select(func.count()).select_from(
        Game).where(Game.user_id == user.id))
    # group_by gives one row per platform / status with how many games it has
    platform_count = db.execute(select(Game.platform, func.count()).where(
        Game.user_id == user.id).group_by(Game.platform)).all()
    status_count = db.execute(select(Game.status, func.count()).where(
        Game.user_id == user.id).group_by(Game.status)).all()
    platform_dict = {platform: count for platform, count in platform_count}
    status_dict = {status: count for status, count in status_count}
    return {"total": game_count, "by_platform": platform_dict, "by_status": status_dict}

# has to stay above /{game_id} or "search" gets read as a game id.
# login is required so nobody else can use up our IGDB requests
@router.get("/search", dependencies=[Depends(get_current_user)])
def search_game(game: str = Query(min_length=2, max_length=100)):
    """Searches IGDB for games.

    Args:
        game: Search text, 2 to 100 characters.

    Returns:
        A list of matching games.

    Raises:
        HTTPException: 422 if the text is too short, 502 if IGDB fails.
    """
    keyword_search = game.strip()
    if not keyword_search or len(keyword_search) < 2:
        raise HTTPException(status_code=422, detail="Search text is too short")
    try:
        return game_query(keyword_search)
    except IGDBError:
        raise HTTPException(status_code=502, detail="Game search not available")


@router.get("/{game_id}", response_model=GameOutput)
def game_details(game_id: int, user:User = Depends(get_current_user),
                 db: Session = Depends(get_db)):
    """Returns one game's details.

    Args:
        game_id: ID of the game.
        user: The logged in user.
        db: Database session.

    Returns:
        The game.

    Raises:
        HTTPException: 404 if the user has no game with this ID.
    """
    game = get_user_game(game_id, user, db)
    if not game:
        raise not_found()
    return game

@router.delete("/{game_id}", status_code=204)
def delete_game(game_id: int, user: User = Depends(get_current_user),
                db: Session = Depends(get_db)):
    """Deletes one of the current user's games.

    Args:
        game_id: ID of the game.
        user: The logged in user.
        db: Database session.

    Raises:
        HTTPException: 404 if the user has no game with this ID.
    """
    game = get_user_game(game_id, user, db)
    if not game:
        raise not_found()
    db.delete(game)
    db.commit()

@router.patch("/{game_id}", response_model=GameOutput)
def update_game(game_id: int, data: GameUpdate, user: User = Depends(get_current_user),
                db: Session = Depends(get_db)):
    """Updates one of the current user's games.

    Args:
        game_id: ID of the game.
        data: The fields to change.
        user: The logged in user.
        db: Database session.

    Returns:
        The updated game.

    Raises:
        HTTPException: 404 if the user has no game with this ID.
        HTTPException: 409 if already added for this system.
    """
    game = get_user_game(game_id, user, db)
    if not game:
        raise not_found()
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(game, field, value)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409, detail="You already added this game for this system")
    db.refresh(game)
    return game






