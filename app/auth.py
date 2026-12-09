import os
from secrets import compare_digest
from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.http import ApiError


bearer = HTTPBearer(auto_error=False)


def identity(token: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    if token is not None:
        for variable, customer in (
            ("AIR_CUSTOMER1_TOKEN", 1),
            ("AIR_CUSTOMER2_TOKEN", 2),
            ("AIR_STAFF_TOKEN", None),
        ):
            configured = os.environ.get(variable)
            if configured and compare_digest(token.credentials.encode(), configured.encode()):
                return customer
    raise ApiError("UNAUTHORIZED")


def buyer(customer: Annotated[int | None, Depends(identity)]):
    if customer is None:
        raise ApiError("FORBIDDEN")
    return customer


def staff(customer: Annotated[int | None, Depends(identity)]):
    if customer is not None:
        raise ApiError("FORBIDDEN")


Buyer = Annotated[int, Depends(buyer)]
