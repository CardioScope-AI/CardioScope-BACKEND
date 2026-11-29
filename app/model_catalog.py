"""A fixed startup snapshot of validated comparison cards, never predictors."""
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from app.model_info import Hash, ModelInfo, StrictModel, Text, read_json, read_release_info, sha256
from app.profile import COLUMNS


class CatalogCard(ModelInfo):
    artifact_sha256: Hash | None
    evidence_kind: Literal['model_release', 'evaluation_report'] = 'model_release'
    evidence_sha256: Hash | None = None

    @model_validator(mode='after')
    def valid_evidence(self):
        if self.evidence_kind == 'evaluation_report':
            if self.artifact_sha256 is not None or self.evidence_sha256 is None or self.model_name not in ('SVC', 'LogisticRegression'):
                raise ValueError('Invalid report-only evidence')
        elif self.artifact_sha256 is None:
            raise ValueError('Model artifact hash required')
        return self


class ReportManifest(StrictModel):
    schema_version: Literal[1]
    evidence_kind: Literal['evaluation_report']
    model_version: Text
    dataset_sha256: Hash
    files: dict[Literal['card.json', 'metadata.json', 'evaluation.json'], Hash]


def read_report_card(path):
    path = Path(path)
    manifest = ReportManifest.model_validate(read_json(path.read_bytes()))
    if not {'card.json', 'metadata.json'} <= set(manifest.files):
        raise ValueError('Incomplete report bundle')
    snapshot = {name: (path.parent/name).read_bytes() for name in manifest.files}
    if any(sha256(data) != manifest.files[name] for name, data in snapshot.items()):
        raise ValueError('Report hash mismatch')
    source = read_json(snapshot['metadata.json'])
    if source['dataset_sha256'] != manifest.dataset_sha256 or source['dataset'] != 'Cleveland':
        raise ValueError('Invalid report provenance')
    data = read_json(snapshot['card.json'])
    if data.get('model_version') != manifest.model_version or data.get('evidence_kind') != 'evaluation_report':
        raise ValueError('Report card mismatch')
    if data.get('features') != list(COLUMNS):
        raise ValueError('Report variables mismatch')
    return CatalogCard.model_validate({**data, 'evidence_sha256': manifest.files['card.json']})


class ModelCatalog(StrictModel):
    schema_version: Literal[1] = 1
    active_model_version: Text
    models: list[CatalogCard] = Field(min_length=1)

    @model_validator(mode="after")
    def coherent(self):
        versions = [info.model_version for info in self.models]
        if len(set(versions)) != len(versions) or versions.count(self.active_model_version) != 1:
            raise ValueError("Invalid active model or duplicate versions")
        if next(card for card in self.models if card.model_version == self.active_model_version).evidence_kind != 'model_release':
            raise ValueError('A report cannot be the active predictor')
        return self


def load_catalog(active_info, candidate_paths, report_paths=()):
    if active_info is None:
        raise ValueError("Active release information unavailable")
    cards = [CatalogCard.model_validate(active_info.model_dump())]
    for path in candidate_paths:
        info = read_release_info(Path(path))
        if info is None or info.model_name not in ('RandomForestClassifier', 'XGBClassifier', 'LogisticRegression'):
            raise ValueError("Expected a supported comparison release")
        cards.append(CatalogCard.model_validate(info.model_dump()))
    cards.extend(read_report_card(path) for path in report_paths)
    return ModelCatalog(active_model_version=active_info.model_version, models=cards)
