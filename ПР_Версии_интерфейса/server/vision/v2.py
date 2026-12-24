"""Сервис vision: адреса версии 2 (Т4.Б3.3). Снаружи – /api/v2/trips/{id}/frames.

Снимков у поездки бывает тысяча, поэтому список отдается страницами, как и список поездок.
"""

from typing import Annotated

from fastapi import APIRouter, Header, Path, Query, Request, Response

from common.errors import errors
from common.etags import tagged
from common.pages import MAX_LIMIT, link, pack, read_cursor
from db import connect
from vision import model
from vision.routes import FRAME_COLUMNS, FrameOut, PngBody, add_frame, frame_or_404, trip_or_404

router = APIRouter(prefix="/v2")
TripId = Annotated[int, Path(ge=1, le=2**31 - 1, description="Номер поездки")]
FrameId = Annotated[int, Path(ge=1, le=2**31 - 1, description="Номер снимка")]
IfNoneMatch = Annotated[str | None, Header(alias="If-None-Match", description="Метка ETag копии, которая уже есть")]
NOT_MODIFIED = {304: {"description": "Копия клиента не устарела"}}


# ================================================================ З6. Снимки страницами

@router.get("/trips/{trip_id}/frames", response_model=list[FrameOut], tags=["Снимки"], summary="Снимки поездки",
            responses=errors(400, 404, 422, 503))
def list_frames(trip_id: TripId, request: Request, response: Response,
                limit: Annotated[int, Query(ge=1, le=MAX_LIMIT, description="Сколько снимков на странице")] = 50,
                cursor: Annotated[str | None, Query(max_length=300, description="Откуда продолжить")] = None):
    """Снимки по порядку. Курсор помнит номер поездки: с курсором от чужой поездки ответ 400."""
    after = read_cursor(cursor, trip=trip_id)
    trip_or_404(trip_id)
    with connect("vision") as conn:
        frames = conn.execute(
            f"""SELECT {FRAME_COLUMNS} FROM frames f JOIN detections d ON d.frame_id = f.id
                WHERE f.trip_id = %s AND f.id > %s ORDER BY f.id LIMIT %s""",
            [trip_id, after["id"] if after else 0, limit + 1]).fetchall()
    if len(frames) > limit:
        frames = frames[:limit]
        response.headers["Link"] = link(request, pack({"trip": trip_id, "id": frames[-1]["id"]}), "next")
    return frames


# ================================================================ Готовая часть

@router.post("/trips/{trip_id}/frames", status_code=201, response_model=FrameOut, tags=["Снимки"],
             summary="Снимок с камеры во время поездки", responses=errors(404, 409, 422, 503))
def create_frame(trip_id: TripId, image: PngBody, response: Response):
    """Тот же прием снимка, что и в версии 1."""
    return add_frame(trip_id, image, response)


# ================================================================ З5. Что можно хранить у клиента

@router.get("/frames/{frame_id}/image", tags=["Снимки"], summary="Файл снимка", response_class=Response,
            responses={200: {"content": {"image/png": {"schema": {"type": "string"}}}}}
            | NOT_MODIFIED | errors(404, 422))
def frame_image(frame_id: FrameId, request: Request, response: Response, if_none_match: IfNoneMatch = None):
    """Файл снимка не меняется никогда, поэтому immutable: год спрашивать о нем незачем."""
    with connect("vision") as conn:
        image = frame_or_404(conn, frame_id)["image"]
    cache = "private, max-age=31536000, immutable"
    ready = tagged(request, response, image, cache)
    return ready or Response(image, media_type="image/png",
                             headers={"ETag": response.headers["etag"], "Cache-Control": cache})


@router.get("/model", tags=["Распознавание"], summary="Паспорт модели", response_model=dict,
            responses=NOT_MODIFIED | errors(422, 503))
def model_card(request: Request, response: Response, if_none_match: IfNoneMatch = None):
    """Паспорт меняется только с новым выпуском: пять минут можно не спрашивать, потом сверить метку."""
    card = model.current()["card"]
    return tagged(request, response, card, "private, max-age=300") or card
