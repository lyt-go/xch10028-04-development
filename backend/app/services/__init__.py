"""领域服务注册表：通用资源路由按模块 key 分派到独立业务服务。"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.services.site_register import SiteRegisterService
from app.services.trench_layout import TrenchLayoutService
from app.services.stratum_record import StratumRecordService
from app.services.artifact_register import ArtifactRegisterService
from app.services.feature_record import FeatureRecordService
from app.services.photography_log import PhotographyLogService
from app.services.drawing_archive import DrawingArchiveService
from app.services.soil_sample_tag import SoilSampleTagService
from app.services.dating_test import DatingTestService
from app.services.restoration_record import RestorationRecordService
from app.services.conservation_env import ConservationEnvService
from app.services.env_exposure import EnvExposureService
from app.services.repair_handover import RepairHandoverService
from app.services.handover_risk import HandoverRiskService
from app.services.ceramic_typology import CeramicTypologyService
from app.services.daily_journal import DailyJournalService
from app.services.survey_mapping import SurveyMappingService
from app.services.field_report import FieldReportService
from app.services.academic_paper import AcademicPaperService
from app.services.cooperation_team import CooperationTeamService
from app.services.public_outreach import PublicOutreachService

SERVICES: dict[str, BaseModuleService] = {
    "site_register": SiteRegisterService(),
    "trench_layout": TrenchLayoutService(),
    "stratum_record": StratumRecordService(),
    "artifact_register": ArtifactRegisterService(),
    "feature_record": FeatureRecordService(),
    "photography_log": PhotographyLogService(),
    "drawing_archive": DrawingArchiveService(),
    "soil_sample_tag": SoilSampleTagService(),
    "dating_test": DatingTestService(),
    "restoration_record": RestorationRecordService(),
    "conservation_env": ConservationEnvService(),
    "env_exposure": EnvExposureService(),
    "repair_handover": RepairHandoverService(),
    "handover_risk": HandoverRiskService(),
    "ceramic_typology": CeramicTypologyService(),
    "daily_journal": DailyJournalService(),
    "survey_mapping": SurveyMappingService(),
    "field_report": FieldReportService(),
    "academic_paper": AcademicPaperService(),
    "cooperation_team": CooperationTeamService(),
    "public_outreach": PublicOutreachService(),
}


def service_for(module: str) -> BaseModuleService | None:
    return SERVICES.get(module)
