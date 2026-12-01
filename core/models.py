from typing import Dict, List, Optional

try:
    from pydantic import BaseModel
    PYDANTIC_AVAILABLE = True
except ImportError:
    PYDANTIC_AVAILABLE = False
    BaseModel = None

if PYDANTIC_AVAILABLE:
    class DBColumnModel(BaseModel):
        name: str
        type: str
        pk: bool = False
        nullable: bool = True
        unique: bool = False
        default: Optional[str] = None
        notes: Optional[str] = None

    class DBRelationshipModel(BaseModel):
        type: str
        to_table: str
        fk: Optional[str] = None
        ref: Optional[str] = None
        notes: Optional[str] = None

    class DBTableModel(BaseModel):
        name: str
        purpose: str
        columns: List[DBColumnModel] = []
        indexes: List[str] = []
        relationships: List[DBRelationshipModel] = []

    class DatabaseSchemaModel(BaseModel):
        tables: List[DBTableModel] = []
        assumptions: List[str] = []

    class FeatureModel(BaseModel):
        id: str
        name: str
        description: str
        priority: str
        user_stories: List[str] = []
        acceptance_criteria: List[str] = []

    class TechnicalRequirementsModel(BaseModel):
        platform: List[str] = []
        technologies: List[str] = []
        database: Optional[str] = None

    class NonFunctionalRequirementModel(BaseModel):
        category: str
        requirement: str

    class RequirementsOutputModel(BaseModel):
        project_name: str
        features: List[FeatureModel] = []
        technical_requirements: TechnicalRequirementsModel
        non_functional_requirements: List[NonFunctionalRequirementModel] = []
        user_roles: List[str] = []
        database_schema: Optional[DatabaseSchemaModel] = None

    class ColorSchemeModel(BaseModel):
        primary: str
        secondary: str
        accent: str
        surface: str
        background: str
        text_primary: str
        error: str
        success: str
        warning: str

    class TypographySizesModel(BaseModel):
        small: Optional[str] = None
        medium: Optional[str] = None
        large: Optional[str] = None
        xlarge: Optional[str] = None

    class TypographyWeightsModel(BaseModel):
        normal: Optional[str] = None
        bold: Optional[str] = None

    class TypographyModel(BaseModel):
        font_family: Optional[str] = None
        heading_font: Optional[str] = None
        body_font: Optional[str] = None
        sizes: Optional[TypographySizesModel] = None
        weights: Optional[TypographyWeightsModel] = None

    class NavigationModel(BaseModel):
        type: str
        items: List[str] = []

    class ComponentModel(BaseModel):
        name: str
        # Which catalog entry this is a use of; see core/design_catalog.py.
        # `type` is no longer required of the model because the ref decides
        # it, and `expand` fills it in before the design is stored -- so a
        # component that omits it still reaches the renderer complete.
        ref: Optional[str] = None
        type: Optional[str] = None
        position: Optional[str] = None
        size: Optional[str] = None
        styling: Optional[str] = None
        interaction: Optional[str] = None
        icon: Optional[str] = None
        has_image: bool = False
        image_type: Optional[str] = None

    class ScreenModel(BaseModel):
        name: str
        purpose: str
        key_components: List[ComponentModel] = []
        feature_ids: List[str] = []
        user_flow: Optional[str] = None

    class DesignOutputModel(BaseModel):
        design_overview: Optional[str] = None
        color_scheme: ColorSchemeModel
        typography: TypographyModel
        navigation: NavigationModel
        screens: List[ScreenModel] = []
        ui_components: List[ComponentModel] = []
        responsive_design: Optional[str] = None
        accessibility: Optional[str] = None
        animations: Optional[str] = None
        icons: Optional[str] = None

    class CycleTaskModel(BaseModel):
        id: str
        title: str
        assigned_agent: Optional[str] = None
        priority: Optional[str] = None
        feature_ids: List[str] = []
        estimate: Optional[int] = None
        depends_on: List[str] = []

    class CyclePlanOutputModel(BaseModel):
        plan_name: str
        tasks: List[CycleTaskModel] = []
        risks: List[str] = []

    class QualityIssueModel(BaseModel):
        severity: Optional[str] = None
        item: Optional[str] = None
        message: Optional[str] = None

    class QualityReportOutputModel(BaseModel):
        artifact_reviewed: List[str] = []
        checklist: Optional[Dict[str, bool]] = None
        issues: List[QualityIssueModel] = []
        required_fixes: List[str] = []
        recommendations: List[str] = []

    class SupportGovernanceOutputModel(BaseModel):
        app_documentation: Optional[str] = None
        baseline_artifacts: List[str] = []
        glossary: Optional[Dict[str, str]] = None

    class SourceFileModel(BaseModel):
        """One file of a generated application.

        `path` is relative and is validated again before anything is written,
        because a model-produced path is untrusted input: see
        `agents/implementation_agent.py`.
        """

        path: str
        content: str
        purpose: Optional[str] = None

    class ImplementationOutputModel(BaseModel):
        """A runnable application, as files rather than as prose.

        This is the first artifact in the pipeline that can be checked instead
        of judged. The other six are specifications, and the only ways to
        assess them are a schema, a traceability count or a blind judge's
        preference. Code either parses or it does not, starts or it does not,
        and passes its tests or does not -- which gives the study an objective
        quality measure it has never had.
        """

        stack: str
        files: List[SourceFileModel] = []
        run_instructions: List[str] = []
        entry_point: Optional[str] = None

    class DeploymentOutputModel(BaseModel):
        """How to run the generated application, as files rather than prose.

        The objective names deployment as an organizational function, and it
        was the only named one with nothing behind it at all. Like
        ImplementationOutputModel this is checkable rather than judgeable: a
        compose file either parses or it does not, a Dockerfile either names a
        base image that exists or it does not, and the ports either line up
        with what the generated server listens on or they do not.

        `target` is the deployment shape (containers, a process manager, a
        platform), kept as a field because the stack decides it and the UI has
        to say which one was produced.
        """

        target: str
        files: List[SourceFileModel] = []
        services: List[str] = []
        run_instructions: List[str] = []
        urls: Dict[str, str] = {}
        notes: List[str] = []

    class PipelinePlanOutputModel(BaseModel):
        steps: List[str] = []
        reason: Optional[str] = None

else:
    DatabaseSchemaModel = None
    RequirementsOutputModel = None
    DesignOutputModel = None
    CyclePlanOutputModel = None
    QualityReportOutputModel = None
    SupportGovernanceOutputModel = None
    PipelinePlanOutputModel = None
    DeploymentOutputModel = None
