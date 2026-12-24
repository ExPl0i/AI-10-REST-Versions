"""Сервис reports: версия 2 (Т4.Б3.4). Снаружи – /api/v2/trips/{id}/report."""

from typing import Annotated

from fastapi import APIRouter, Header, Path, Request, Response

from common.errors import errors
from common.etags import tagged
from reports.routes import ReportOut, get_report

router = APIRouter(prefix="/v2")


@router.get("/trips/{trip_id}/report", response_model=ReportOut, tags=["Отчеты"], summary="Отчет по поездке",
            responses={304: {"description": "Копия клиента не устарела"}} | errors(404, 422, 503))
def read_report(trip_id: Annotated[int, Path(ge=1, le=2**31 - 1, description="Номер поездки")],
                request: Request, response: Response,
                if_none_match: Annotated[str | None, Header(alias="If-None-Match",
                                                            description="Метка копии, которая уже есть")] = None):
    report = get_report(trip_id)
    return tagged(request, response, report) or report
