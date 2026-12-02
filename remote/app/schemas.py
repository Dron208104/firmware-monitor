from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_DB_ID = 2**63 - 1
DbId = Annotated[int, Field(gt=0, le=MAX_DB_ID)]

def parse_db_id(value: object) -> int:
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 19:
        value = int(value)
    if type(value) is not int or not 1 <= value <= MAX_DB_ID:
        raise ValueError("Некорректный идентификатор")
    return value

class DeviceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    csrf: str
    name: str = Field(max_length=120)
    address: str = Field(max_length=45)
    vendor_id: DbId | None = None
    model_id: DbId | None = None
    custom_model: str | None = Field(default=None, max_length=120)
    icon_type: Literal["switch", "router"] = "switch"
    version_source: str = "snmp"
    snmp_version: str = "2c"
    snmp_port: int = 161
    community: str | None = None
    description: str | None = Field(default=None, max_length=1000)
    auto_check: bool = True
    snmpv3_username: str | None = None
    security_level: str | None = None
    auth_protocol: str | None = None
    auth_password: str | None = None
    privacy_protocol: str | None = None
    privacy_password: str | None = None
    installed_version: str | None = Field(default=None, max_length=120)
    folder_id: DbId | None = None
    profile_id: DbId | None = None
    hardware_revision: str | None = Field(default=None, max_length=20)

    @field_validator("folder_id", "profile_id", mode="before")
    @classmethod
    def empty_folder_is_none(cls, value):
        return None if value == "" else value

class DeviceOut(BaseModel):
    id: int
    name: str
    address: str
    vendor: str
    model: str
    icon_type: Literal["switch", "router"]
    acquisition_method: str
    connection_type: str
    version_source: str
    management_port: int
    installed_version: str | None
    available_version: str | None
    description: str | None
    auto_check: bool
    status: str
    last_checked_at: str | None
    latest_checked_at: str | None = None
    latest_check_status: str | None = None
    download_url: str | None = None
    firmware_page_url: str | None = None
    changelog_url: str | None = None
    folder_id: int | None = None
    hardware_revision: str | None = None
