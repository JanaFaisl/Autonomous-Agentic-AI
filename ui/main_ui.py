import copy
import html as _html
import os
import re
import json
import time
import warnings
import sys
import io
from typing import Dict, List, Any, Optional, Tuple

import requests
import streamlit as st
from dotenv import load_dotenv

try:
    import pandas as pd
    PANDAS_AVAILABLE = True
except ImportError:
    PANDAS_AVAILABLE = False
    pd = None

from utils.net_safety import check_database_url, safe_get
from utils.project_export import build_files_zip
from utils.code_scaffold import build_scaffold_files
from core.traceability import build_trace_matrix, diff_requirements, change_impact
from utils.self_heal import self_heal, validate_project
from utils.fix_gaps import failing_checks, fix_gaps, group_fixable, issues_by_check
from core.test_cases import generate_test_cases, render_test_stubs
from core.utils import get_component_icon_glyph
from utils.prototype_bridge import build_bridge as build_prototype_bridge
from ui.prototype_render import build_device_html
from core.constants import DEFAULT_MODEL, DEFAULT_TEMPERATURE
from core.language import LANGUAGES, is_rtl, set_language
from ui import i18n
from utils.schema_labels import arabic_labels, schema_key

try:
    from db import (
        init_db, save_input, save_click, save_navigation, save_artifact,
        list_sessions, load_session_artifacts,
        add_customer, list_customers, add_project, list_projects,
        set_project_status, link_session_to_project, project_sessions,
        project_latest_artifacts, PROJECT_STATUSES
    )
    # Initialize database on import
    init_db()
except ImportError:
    # Fallback if db.py doesn't exist yet
    def init_db(): pass
    def save_input(*args, **kwargs): pass
    def save_click(*args, **kwargs): pass
    def save_navigation(*args, **kwargs): pass
    def save_artifact(*args, **kwargs): return 0
    def list_sessions(*args, **kwargs): return []
    def load_session_artifacts(*args, **kwargs): return {}
    def add_customer(*args, **kwargs): return None
    def list_customers(*args, **kwargs): return []
    def add_project(*args, **kwargs): return None
    def list_projects(*args, **kwargs): return []
    def set_project_status(*args, **kwargs): return False
    def link_session_to_project(*args, **kwargs): return False
    def project_sessions(*args, **kwargs): return []
    def project_latest_artifacts(*args, **kwargs): return {}
    PROJECT_STATUSES = ("enquiry", "active", "delivered", "on_hold", "cancelled")


# The artifact kinds, and the session_state key each one is held under while
# the app runs. Resuming is just this mapping applied in the other direction.
_RESUMABLE: Dict[str, str] = {
    "requirements": "requirements_for_review",
    "design": "interface_design",
    "cycle_plan": "cycle_plan",
    "quality_report": "quality_report",
    "support_governance": "support_governance",
}


def _save_chat() -> None:
    """Write the conversation down, so a session is more than its outcome.

    `chat_history` lived only in `st.session_state`, which means every
    conversation this system has ever held is gone: what survived was the
    requirements artifact distilled from it. The owner console can show what
    people asked for, but not how they asked, and nothing can recover the
    earlier ones -- so start now.

    Saved under its own kind, outside `ARTIFACT_KIND_ALIASES` on purpose: a
    transcript is not project work, and must not appear among the artifacts
    the client-facing resume list and portfolio present as deliverables.
    """
    messages = [
        {"role": m.get("role", "user"), "content": str(m.get("content") or "")}
        for m in (st.session_state.get("chat_history") or [])
        if isinstance(m, dict) and str(m.get("content") or "").strip()
    ]
    if not messages:
        return
    try:
        save_artifact(st.session_state.get("session_id", ""), "chat",
                      {"messages": messages, "turns": len(messages)})
    except Exception:  # noqa: BLE001 -- a lost transcript must not lose the chat
        pass


def _resume_session(session_id: str) -> Dict[str, Any]:
    """Load a previous session's artifacts into this one. Returns what landed.

    Every artifact kind was already being saved, and `get_latest_artifact` was
    already written, but the id needed to find them was minted fresh on every
    start -- so the work was stored and unreachable. This is the way back in.

    The resumed session keeps its own id, so new work is saved under the new
    session and the old one is left as it was. That is deliberate: a resume
    that wrote back into the source would overwrite the history it was
    resuming from.
    """
    loaded = load_session_artifacts(session_id) or {}
    landed: Dict[str, Any] = {}
    for kind, state_key in _RESUMABLE.items():
        payload = loaded.get(kind)
        if isinstance(payload, dict) and payload and "error" not in payload:
            st.session_state[state_key] = payload
            landed[kind] = payload
    if "requirements" in landed:
        # Requirements drive every downstream tab's enabled state, and a
        # resumed set has already been through review.
        st.session_state.requirements_confirmed = True
    st.session_state.resumed_from = session_id
    return landed

# ----------------------------
# ENVIRONMENT SETUP
# ----------------------------
load_dotenv(override=True)

# Disable CrewAI telemetry and tracing to avoid signal handler errors and trace output in Streamlit
os.environ["CREWAI_DISABLE_TELEMETRY"] = "1"
# Skip first-run trace prompts and "tracing preference saved" panels (non-interactive / Streamlit)
os.environ["CREWAI_TESTING"] = "true"
os.environ["DISABLE_TELEMETRY"] = "1"
os.environ["DO_NOT_TRACK"] = "1"
# Disable interactive prompts and execution traces
os.environ["LANGCHAIN_TRACING_V2"] = "false"
os.environ["LANGCHAIN_VERBOSE"] = "false"
os.environ["CREWAI_VERBOSE"] = "false"
# Disable LangSmith and CrewAI Plus tracing
os.environ["LANGCHAIN_ENDPOINT"] = ""
os.environ["LANGCHAIN_API_KEY"] = ""
os.environ["LANGCHAIN_PROJECT"] = ""
os.environ["CREWAI_PLUS_API_KEY"] = ""
os.environ["CREWAI_PLUS_ENABLED"] = "false"

# Suppress warnings from CrewAI telemetry
warnings.filterwarnings("ignore", category=RuntimeWarning, module="crewai")
warnings.filterwarnings("ignore", message=".*signal.*", category=RuntimeWarning)

# Keep OpenAI import for backward compatibility if any code still references it
OpenAI = None

try:
    # Suppress telemetry signal handler errors during import
    # CrewAI tries to register signal handlers which fails in Streamlit's thread context
    old_stderr = sys.stderr
    sys.stderr = io.StringIO()
    
    try:
        from crewai import Agent, LLM, Task, Crew
        from crewai.process import Process

        try:
            from crewai.events.listeners.tracing.utils import (
                set_suppress_tracing_messages,
            )

            set_suppress_tracing_messages(True)
        except Exception:
            pass

        CREWAI_AVAILABLE = True
    except Exception:
        # If import fails, we'll handle it below
        CREWAI_AVAILABLE = False
    finally:
        # Restore stderr
        sys.stderr = old_stderr
        
    if not CREWAI_AVAILABLE:
        Agent = None
        LLM = None
        Task = None
        Crew = None
        Process = None
        
except ImportError:
    CREWAI_AVAILABLE = False
    Agent = None
    LLM = None
    Task = None
    Crew = None
    Process = None


# ----------------------------
# CONSTANTS
# ----------------------------
# Thought Patterns to Filter
THOUGHT_PATTERNS = [
    r'^I\s+now\s+can\s+give',
    r'^I\s+can\s+give',
    r'^Now\s+I\s+can',
    r'^I\s+will\s+now',
    r'great\s+answer',
    r'let\s+me\s+think',
    r'^I\s+think',
    r'^Let\s+me',
    r'^I\s+now',
    r'can\s+give\s+a\s+great',
]

THOUGHT_INDICATORS = [
    'i now can give',
    'i can give',
    'great answer',
    'now i can',
    'let me think',
]

# ----------------------------
# PYDANTIC MODELS FOR CREWAI OUTPUT
# ----------------------------
try:
    from pydantic import BaseModel
    PYDANTIC_AVAILABLE = True
except ImportError:
    PYDANTIC_AVAILABLE = False
    BaseModel = None
    Field = None

if PYDANTIC_AVAILABLE:
    # Requirements Output Model
    class DBColumnModel(BaseModel):
        name: str
        type: str
        pk: bool = False
        nullable: bool = True
        unique: bool = False
        default: Optional[str] = None
        notes: Optional[str] = None

    class DBRelationshipModel(BaseModel):
        type: str  # one-to-many, many-to-one, many-to-many, one-to-one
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
        priority: str  # High/Medium/Low
        user_stories: List[str] = []
        acceptance_criteria: List[str] = []

    class TechnicalRequirementsModel(BaseModel):
        platform: List[str] = []
        technologies: List[str] = []
        database: Optional[str] = None

    class RequirementsOutputModel(BaseModel):
        project_name: str
        features: List[FeatureModel] = []
        technical_requirements: TechnicalRequirementsModel
        user_roles: List[str] = []
        database_schema: Optional[DatabaseSchemaModel] = None

    # Design Output Models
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
        type: str  # top/bottom/side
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

    # TSPi Agent Output Models
    class CycleTaskModel(BaseModel):
        id: str
        title: str
        assigned_agent: Optional[str] = None
        priority: Optional[str] = None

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

    class PipelinePlanOutputModel(BaseModel):
        """Execution order of pipeline steps (orchestrator output)."""
        steps: List[str] = []  # e.g. ["design", "planning", "quality", "support"]
        reason: Optional[str] = None
else:
    # Placeholders when Pydantic is not available
    RequirementsOutputModel = None
    DesignOutputModel = None
    CyclePlanOutputModel = None
    QualityReportOutputModel = None
    SupportGovernanceOutputModel = None
    PipelinePlanOutputModel = None

# ----------------------------
# UTILITY FUNCTIONS
# ----------------------------
def suppress_stderr(func):
    """Context manager to suppress stderr during function execution."""
    def wrapper(*args, **kwargs):
        old_stderr = sys.stderr
        sys.stderr = io.StringIO()
        try:
            return func(*args, **kwargs)
        finally:
            sys.stderr = old_stderr
    return wrapper


def create_error_response(error: str, solution: str, **kwargs) -> Dict[str, Any]:
    """Create a standardized error response dictionary."""
    response = {
        "error": error,
        "solution": solution,
    }
    response.update(kwargs)
    return response


def extract_hex(color_str: Optional[str], fallback: str) -> str:
    """Extract hex color code from string."""
    if not color_str:
        return fallback
    hex_match = re.search(r"#([A-Fa-f0-9]{6}|[A-Fa-f0-9]{3})", color_str)
    if hex_match:
        return hex_match.group(0)
    parts = str(color_str).strip().split()
    if parts and parts[0].startswith("#"):
        return parts[0]
    return fallback


def safe_str(x: Any, default: str = "") -> str:
    """Safely convert value to string."""
    return x if isinstance(x, str) and x.strip() else default


def _h(s: str) -> str:
    """Escape a string for safe embedding in HTML text or attribute values."""
    return _html.escape(str(s), quote=True)




def parse_choice_block(text: str) -> Optional[Tuple[str, List[str]]]:
    """Detect and parse multiple choice format: 'Question text [A|B|C|D]'."""
    if not text:
        return None
    m = re.search(r"(.+?)\s*\[([^\]]+)\]", text, re.IGNORECASE | re.DOTALL)
    if not m:
        return None
    q = m.group(1).strip()
    choices = [c.strip() for c in m.group(2).split("|") if c.strip()]
    if len(choices) < 2:
        return None
    return q, choices


def strip_choice_block(text: str) -> str:
    """Remove the trailing '[A | B | C]' marker so the chat bubble shows the question only.
    Keeps original text untouched if no choice block is present."""
    if not text:
        return text
    parsed = parse_choice_block(text)
    if parsed is None:
        return text
    q, _ = parsed
    return q

def parse_json_from_text(text: str) -> Dict[str, Any]:
    """Robustly parse JSON from text, handling markdown code blocks and extra text."""
    try:
        if not text:
            return {
                "error": "Empty response",
                "raw_response": "",
            }
        
        text = text.strip()
        
        # Remove markdown code blocks
        text = re.sub(r"```json\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"```\s*", "", text)
        
        # Try to find JSON object - look for opening brace
        json_start = text.find('{')
        if json_start == -1:
            return {
                "error": "No JSON object found in response",
                "raw_response": text[:1000],
            }
        
        # Find matching closing brace
        brace_count = 0
        json_end = -1
        for i in range(json_start, len(text)):
            if text[i] == '{':
                brace_count += 1
            elif text[i] == '}':
                brace_count -= 1
                if brace_count == 0:
                    json_end = i + 1
                    break
        
        if json_end == -1:
            # Try to find the last closing brace as fallback
            json_end = text.rfind('}')
            if json_end > json_start:
                json_end += 1
            else:
                return {
                    "error": "Incomplete JSON object (missing closing brace)",
                    "raw_response": text[:1000],
                }
        
        candidate = text[json_start:json_end]
        
        # Fix common JSON issues
        candidate = re.sub(r",\s*}", "}", candidate)  # Trailing commas before }
        candidate = re.sub(r",\s*]", "]", candidate)  # Trailing commas before ]
        candidate = re.sub(r",\s*,", ",", candidate)  # Double commas
        
        # Try to parse
        parsed = json.loads(candidate)
        if isinstance(parsed, dict):
            return parsed

        return {
            "error": "Response JSON is not an object",
            "raw_response": text[:1000],
            "extracted_json": candidate[:500],
        }
    except json.JSONDecodeError as e:
        # Provide more helpful error message
        error_pos = getattr(e, 'pos', None)
        error_msg = str(e)
        if error_pos:
            start = max(0, error_pos - 50)
            end = min(len(text), error_pos + 50)
            context = text[start:end]
            error_msg = f"{error_msg} (near position {error_pos}: ...{context}...)"
        
        return {
            "error": f"JSON parsing error: {error_msg}",
            "raw_response": text[:1000],
            "json_error": str(e),
        }
    except Exception as e:
        return {
            "error": f"Could not parse JSON: {e}",
            "raw_response": text[:1000] if text else "",
        }


def extract_crewai_output(result) -> str:
    """
    Robustly extract output from CrewAI result object.
    Handles various result structures and returns the actual task output.
    """
    if not result:
        return ""
    
    content = None
    original_content = None
    
    # Method 1: Try tasks_output (most reliable in newer CrewAI versions)
    if hasattr(result, 'tasks_output'):
        tasks_output = result.tasks_output
        if isinstance(tasks_output, list) and len(tasks_output) > 0:
            task_output = tasks_output[0]
            # Priority: json_dict (Pydantic-validated), json, then raw/output/content
            # Note: json_dict/json are dicts, not strings, so we skip them here
            # They should be handled by the caller before calling this function
            for attr in ['raw', 'output', 'content', 'result', 'messages']:
                if hasattr(task_output, attr):
                    val = getattr(task_output, attr)
                    if isinstance(val, str) and val.strip():
                        content = val
                        original_content = val
                        break
                    elif isinstance(val, list) and len(val) > 0:
                        # If messages list, try to extract content from last message
                        if attr == 'messages':
                            for msg in reversed(val):
                                if hasattr(msg, 'content') and isinstance(msg.content, str) and msg.content.strip():
                                    content = msg.content
                                    original_content = content
                                    break
                            if content:
                                break
            
            # If no direct attribute, check __dict__ deeply
            if not content and hasattr(task_output, '__dict__'):
                task_dict = task_output.__dict__
                # Look for any string attribute that might contain output
                json_candidates = []
                other_candidates = []
                
                for key, val in task_dict.items():
                    if isinstance(val, str) and val.strip() and len(val) > 10:
                        # Prefer attributes that likely contain JSON
                        if '{' in val or '[' in val:
                            json_candidates.append((key, val))
                        else:
                            other_candidates.append((key, val))
                    elif isinstance(val, (dict, list)):
                        # Recursively search nested structures
                        def search_nested(obj, path=""):
                            found = []
                            if isinstance(obj, dict):
                                for k, v in obj.items():
                                    if isinstance(v, str) and v.strip() and len(v) > 10:
                                        if '{' in v or '[' in v:
                                            found.append((f"{path}.{k}", v))
                                        else:
                                            found.append((f"{path}.{k}", v))
                                    elif isinstance(v, (dict, list)):
                                        found.extend(search_nested(v, f"{path}.{k}"))
                            elif isinstance(obj, list):
                                for i, item in enumerate(obj):
                                    if isinstance(item, str) and item.strip() and len(item) > 10:
                                        if '{' in item or '[' in item:
                                            found.append((f"{path}[{i}]", item))
                                    elif isinstance(item, (dict, list)):
                                        found.extend(search_nested(item, f"{path}[{i}]"))
                            return found
                        
                        nested_results = search_nested(val, key)
                        for path, nested_val in nested_results:
                            if '{' in nested_val or '[' in nested_val:
                                json_candidates.append((path, nested_val))
                            else:
                                other_candidates.append((path, nested_val))
                
                # Prefer JSON-like content
                if json_candidates:
                    content = json_candidates[0][1]
                    original_content = content
                elif other_candidates:
                    content = other_candidates[0][1]
                    original_content = content
                
                # Last resort: convert task_output to string
                if not content:
                    content = str(task_output)
                    original_content = content
    
    # Method 2: Try direct result attributes
    if not content:
        for attr in ['raw', 'output', 'content', 'result']:
            if hasattr(result, attr):
                val = getattr(result, attr)
                if isinstance(val, str) and val.strip():
                    content = val
                    original_content = val
                    break
                elif isinstance(val, list) and len(val) > 0:
                    # If it's a list, try to get string from first item
                    first_item = val[0]
                    if isinstance(first_item, str) and first_item.strip():
                        content = first_item
                        original_content = content
                        break
                    elif hasattr(first_item, 'raw'):
                        raw_val = getattr(first_item, 'raw', '')
                        if raw_val and isinstance(raw_val, str) and raw_val.strip():
                            content = raw_val
                            original_content = content
                            break
    
    # Method 3: Inspect __dict__ for any string values
    if not content and hasattr(result, '__dict__'):
        result_dict = result.__dict__
        # Look for string values, prioritizing those with JSON-like content
        json_candidates = []
        other_candidates = []
        
        def search_dict(d, path=""):
            for key, val in d.items():
                if isinstance(val, str) and val.strip() and len(val) > 10:
                    if '{' in val or '[' in val:
                        json_candidates.append((f"{path}.{key}", val))
                    else:
                        other_candidates.append((f"{path}.{key}", val))
                elif isinstance(val, list) and len(val) > 0:
                    for i, item in enumerate(val):
                        if isinstance(item, str) and item.strip() and len(item) > 10:
                            if '{' in item or '[' in item:
                                json_candidates.append((f"{path}.{key}[{i}]", item))
                            else:
                                other_candidates.append((f"{path}.{key}[{i}]", item))
                        elif isinstance(item, dict) and hasattr(item, '__dict__'):
                            search_dict(item.__dict__, f"{path}.{key}[{i}]")
                elif isinstance(val, dict) and hasattr(val, '__dict__'):
                    search_dict(val.__dict__, f"{path}.{key}")
        
        search_dict(result_dict)
        
        # Prefer JSON-like content
        if json_candidates:
            content = json_candidates[0][1]
            original_content = content
        elif other_candidates:
            content = other_candidates[0][1]
            original_content = content
    
    # Method 4: Last resort - string conversion
    if not content:
        content = str(result)
        original_content = content
    
    # Clean up the content
    if content:
        content = content.strip()
        original_content = original_content.strip() if original_content else content
        
        # Remove common CrewAI/LangChain prefixes
        content = re.sub(r'^Thought:\s*', '', content, flags=re.IGNORECASE | re.MULTILINE)
        content = re.sub(r'^Action:\s*', '', content, flags=re.IGNORECASE | re.MULTILINE)
        content = re.sub(r'^Observation:\s*', '', content, flags=re.IGNORECASE | re.MULTILINE)
        content = re.sub(r'^Final Answer:\s*', '', content, flags=re.IGNORECASE | re.MULTILINE)
        content = re.sub(r'^Reflection:\s*', '', content, flags=re.IGNORECASE | re.MULTILINE)
        
        # Filter out pure thought/reflection lines (but keep if it's the only content)
        lines = content.split('\n')
        filtered_lines = []
        has_json = any('{' in line or '[' in line for line in lines)
        
        # Common thought patterns to filter
        thought_patterns = THOUGHT_PATTERNS
        
        for line in lines:
            line_stripped = line.strip()
            # Only filter thoughts if we have JSON content elsewhere
            if has_json:
                is_thought = False
                for pattern in thought_patterns:
                    if re.search(pattern, line_stripped, re.IGNORECASE):
                        is_thought = True
                        break
                if is_thought:
                    continue
            filtered_lines.append(line)
        
        content = '\n'.join(filtered_lines).strip()
        
        # Check if content is ONLY thoughts (no JSON)
        is_only_thought = False
        if content and not has_json:
            # Check if the entire content matches thought patterns
            content_lower = content.lower()
            if any(indicator in content_lower for indicator in THOUGHT_INDICATORS):
                is_only_thought = True
        
        # If we only have thoughts and no JSON, return empty to trigger retry
        if is_only_thought:
            return ""
        
        # If filtering removed everything but we had original content, 
        # and original doesn't have JSON, return empty to trigger retry
        if not content and original_content:
            # Check if original is just thoughts
            original_lower = original_content.lower()
            if any(indicator in original_lower for indicator in THOUGHT_INDICATORS):
                return ""  # Return empty to trigger retry with more explicit prompt
    
    return content if content else ""


# ----------------------------
# TAB NAVIGATION
# ----------------------------
def navigate_tabs_js(target_index: int) -> None:
    """JavaScript hack to programmatically switch Streamlit tabs."""
    js = f"""
    <script>
    (function () {{
      function isScrollable(el) {{
        if (!el) return false;
        const style = window.getComputedStyle(el);
        const oy = style.overflowY;
        return (oy === 'auto' || oy === 'scroll') && el.scrollHeight > el.clientHeight;
      }}

      function scrollEverythingToTop(doc) {{
        try {{
          const candidates = [
            doc.documentElement,
            doc.body,
            doc.querySelector('section.main'),
            doc.querySelector('div[data-testid="stAppViewContainer"]'),
            doc.querySelector('div[data-testid="stMain"]'),
            doc.querySelector('.main'),
            doc.querySelector('.block-container'),
          ].filter(Boolean);

          for (const el of candidates) {{
            try {{ el.scrollTop = 0; }} catch (e) {{}}
          }}

          const all = doc.querySelectorAll('*');
          for (const el of all) {{
            if (isScrollable(el)) {{
              try {{ el.scrollTop = 0; }} catch (e) {{}}
            }}
          }}

          const anchor = doc.querySelector('#top-anchor');
          if (anchor) {{
            try {{
              doc.defaultView.location.hash = 'top-anchor';
            }} catch(e) {{}}
            try {{
              anchor.scrollIntoView({{ behavior: 'auto', block: 'start', inline: 'nearest' }});
            }} catch(e) {{}}
          }}
        }} catch (e) {{}}
      }}

      function clickTab(doc) {{
        try {{
          // Try multiple selectors for Streamlit tabs
          let tabs = null;
          let clicked = false;
          
          // Method 1: Standard Streamlit tab selector
          tabs = doc.querySelectorAll('[data-baseweb="tab"]');
          if (tabs && tabs.length > {target_index}) {{
            const tab = tabs[{target_index}];
            if (tab && !tab.hasAttribute('aria-selected') || tab.getAttribute('aria-selected') !== 'true') {{
              tab.click();
              // Also dispatch events to ensure it works
              tab.dispatchEvent(new MouseEvent('click', {{ bubbles: true, cancelable: true }}));
              clicked = true;
            }}
          }}
          
          // Method 2: Button with tab role
          if (!clicked) {{
            tabs = doc.querySelectorAll('button[data-baseweb="tab"]');
            if (tabs && tabs.length > {target_index}) {{
              const tab = tabs[{target_index}];
              tab.click();
              tab.dispatchEvent(new MouseEvent('click', {{ bubbles: true, cancelable: true }}));
              clicked = true;
            }}
          }}
          
          // Method 3: Role-based selector
          if (!clicked) {{
            tabs = doc.querySelectorAll('[role="tab"]');
            if (tabs && tabs.length > {target_index}) {{
              const tab = tabs[{target_index}];
              tab.click();
              tab.dispatchEvent(new MouseEvent('click', {{ bubbles: true, cancelable: true }}));
              clicked = true;
            }}
          }}
          
          // Method 4: Find by tab list container
          if (!clicked) {{
            const tabList = doc.querySelector('[data-baseweb="tab-list"]');
            if (tabList) {{
              const tabButtons = tabList.querySelectorAll('button, [role="tab"]');
              if (tabButtons && tabButtons.length > {target_index}) {{
                const tab = tabButtons[{target_index}];
                tab.click();
                tab.dispatchEvent(new MouseEvent('click', {{ bubbles: true, cancelable: true }}));
                clicked = true;
              }}
            }}
          }}
          
          return clicked;
        }} catch (e) {{
          console.error('Tab click error:', e);
        }}
        return false;
      }}

      function runOnce() {{
        let pdoc = null;
        try {{ pdoc = window.parent.document; }} catch(e) {{}}
        const cdoc = document;

        let success = false;
        if (pdoc) {{
          success = clickTab(pdoc) || success;
        }}
        success = clickTab(cdoc) || success;

        if (success) {{
          if (pdoc) scrollEverythingToTop(pdoc);
          scrollEverythingToTop(cdoc);
        }}
        return success;
      }}

      // Wait for DOM to be ready
      function waitForTabs() {{
        let tries = 0;
        const maxTries = 80;  // Increased tries for better reliability
        const interval = setInterval(() => {{
          tries++;
          const success = runOnce();
          if (success) {{
            clearInterval(interval);
            return;
          }}
          if (tries >= maxTries) {{
            clearInterval(interval);
            console.warn('Tab navigation: Max tries reached');
          }}
        }}, 30);  // Faster interval for quicker response
      }}

      // Run when DOM is ready
      if (document.readyState === 'loading') {{
        document.addEventListener('DOMContentLoaded', waitForTabs);
      }} else {{
        waitForTabs();
      }}

      // Also try immediately and with delays as fallback
      setTimeout(runOnce, 0);
      setTimeout(runOnce, 10);
      setTimeout(runOnce, 50);
      setTimeout(runOnce, 100);
      setTimeout(runOnce, 200);
      setTimeout(runOnce, 400);
    }})();
    </script>
    """
    # st.iframe does not allow height=0; "content" keeps the injected script block minimal.
    st.iframe(js, height="content", width="stretch")


# ----------------------------
# CREWAI SETUP
# ----------------------------
def get_llm():
    """Get CrewAI LLM instance (crewai.llm.LLM), not LangChain chat models.

    CrewAI Agent.llm must be a model name string or crewai.llms.base_llm.BaseLLM;
    LangChain's ChatOpenAI is not accepted.
    """
    if not CREWAI_AVAILABLE or not LLM:
        return None

    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        return None

    # CrewAI uses LiteLLM under the hood — prefix with "anthropic/" for correct routing
    model_str = DEFAULT_MODEL if DEFAULT_MODEL.startswith("anthropic/") else f"anthropic/{DEFAULT_MODEL}"
    try:
        extra = {} if "-5-" in DEFAULT_MODEL else {"temperature": DEFAULT_TEMPERATURE}  # Claude 5 rejects temperature
        return LLM(model=model_str, api_key=api_key, timeout=30, **extra)
    except Exception:
        return None


# ----------------------------
# REQUIREMENT ANALYST AGENT (CrewAI)
# ----------------------------


try:
    from agents.requirements_agent import RequirementsAnalystAgent
    from agents.design_agent import DesignGenerationAgent
    from agents.chat_agent import ChatAssistantAgent, call_chat_assistant
    from agents.planning_agent import PlanningManagerAgent
    from agents.quality_agent import QualityManagerAgent
    from agents.support_agent import SupportManagerAgent
    from agents.database_agent import DatabaseAgent
    from agents.project_manager_agent import ProjectManagerAgent
except Exception:
    RequirementsAnalystAgent = None
    DesignGenerationAgent = None
    ChatAssistantAgent = None
    PlanningManagerAgent = None
    QualityManagerAgent = None
    SupportManagerAgent = None
    DatabaseAgent = None
    ProjectManagerAgent = None
    call_chat_assistant = None


def _ensure_agent_imports() -> None:
    """Lazily import agent classes so `agents/*` can import ui.main_ui without circular import."""
    global RequirementsAnalystAgent
    global DesignGenerationAgent
    global ChatAssistantAgent
    global PlanningManagerAgent
    global QualityManagerAgent
    global SupportManagerAgent
    global DatabaseAgent
    global ProjectManagerAgent
    global call_chat_assistant

    if (
        RequirementsAnalystAgent is not None
        and DesignGenerationAgent is not None
        and ChatAssistantAgent is not None
        and PlanningManagerAgent is not None
        and QualityManagerAgent is not None
        and SupportManagerAgent is not None
        and DatabaseAgent is not None
        and ProjectManagerAgent is not None
        and call_chat_assistant is not None
    ):
        return

    from agents.requirements_agent import RequirementsAnalystAgent as _RequirementsAnalystAgent
    from agents.design_agent import DesignGenerationAgent as _DesignGenerationAgent
    from agents.chat_agent import ChatAssistantAgent as _ChatAssistantAgent
    from agents.chat_agent import call_chat_assistant as _call_chat_assistant
    from agents.planning_agent import PlanningManagerAgent as _PlanningManagerAgent
    from agents.quality_agent import QualityManagerAgent as _QualityManagerAgent
    from agents.support_agent import SupportManagerAgent as _SupportManagerAgent
    from agents.database_agent import DatabaseAgent as _DatabaseAgent
    from agents.project_manager_agent import ProjectManagerAgent as _ProjectManagerAgent

    RequirementsAnalystAgent = _RequirementsAnalystAgent
    DesignGenerationAgent = _DesignGenerationAgent
    ChatAssistantAgent = _ChatAssistantAgent
    PlanningManagerAgent = _PlanningManagerAgent
    QualityManagerAgent = _QualityManagerAgent
    SupportManagerAgent = _SupportManagerAgent
    DatabaseAgent = _DatabaseAgent
    ProjectManagerAgent = _ProjectManagerAgent
    call_chat_assistant = _call_chat_assistant


def run_full_pipeline(api_key: str, session_id: str) -> Dict[str, Any]:
    """Run the full pipeline: requirements → database → design → planning → quality → support. Manages workflow state and stores intermediate artifacts."""
    _ensure_agent_imports()
    req = st.session_state.get("requirements_for_review")
    chat_history = st.session_state.get("chat_history") or []
    has_valid_req = req and isinstance(req, dict) and "error" not in req
    if not has_valid_req and not chat_history:
        return create_error_response("No valid requirements and no chat history", "Generate requirements in Chat → Review first, or run pipeline after a conversation.")

    req = req if has_valid_req else {}
    project_mgr = ProjectManagerAgent(api_key)
    steps = project_mgr.get_execution_plan(
        req if req else {"project_name": "From chat", "features": []},
        has_requirements=has_valid_req,
        has_database=bool(has_valid_req and (req or {}).get("database_schema") and isinstance((req or {}).get("database_schema"), dict) and (req or {}).get("database_schema", {}).get("tables")),
        has_design=bool(st.session_state.get("interface_design") and "error" not in (st.session_state.get("interface_design") or {})),
        has_planning=bool(st.session_state.get("cycle_plan") and "error" not in (st.session_state.get("cycle_plan") or {})),
        has_quality=bool(st.session_state.get("quality_report") and "error" not in (st.session_state.get("quality_report") or {})),
        has_support=bool(st.session_state.get("support_governance") and "error" not in (st.session_state.get("support_governance") or {})),
    )

    st.session_state.setdefault("pipeline_step", None)
    st.session_state.setdefault("pipeline_completed_steps", [])
    st.session_state["pipeline_running"] = True
    st.session_state["pipeline_errors"] = {}
    st.session_state["pipeline_completed_steps"] = []

    for step in steps:
        st.session_state["pipeline_step"] = step
        req = st.session_state.get("requirements_for_review") or {}
        if not isinstance(req, dict) or "error" in req:
            req = {}
        db_schema = req.get("database_schema") if isinstance(req, dict) else None

        try:
            if step == "requirements":
                # Requirements is the only hard-stop: everything else depends on it
                if has_valid_req or not chat_history:
                    st.session_state["pipeline_completed_steps"].append("requirements")
                    continue
                convo = "\n".join([f"{m.get('role', 'user')}: {m.get('content', '')}" for m in chat_history])
                analyzer = st.session_state.get("analyzer")
                if not analyzer or not getattr(analyzer, "api_key", None):
                    analyzer = RequirementsAnalystAgent()
                    analyzer.api_key = api_key
                    analyzer.headers = {
                        "x-api-key": api_key,
                        "anthropic-version": "2023-06-01",
                        "Content-Type": "application/json",
                    } if api_key else {}
                else:
                    analyzer.api_key = api_key
                    analyzer.headers = {
                        "x-api-key": api_key,
                        "anthropic-version": "2023-06-01",
                        "Content-Type": "application/json",
                    } if api_key else {}
                result = analyzer.analyze_requirements(convo, max_retries=1)
                st.session_state.requirements_for_review = result
                if "error" in result:
                    # Requirements failing is fatal — nothing else can run without them
                    st.session_state["pipeline_errors"]["requirements"] = result.get("error", "Requirements failed")
                    break
                st.session_state["pipeline_completed_steps"].append("requirements")
                try:
                    save_artifact(session_id, "requirements", result)
                except Exception:
                    pass
                req = result

            elif step == "database":
                if not req or "error" in req:
                    st.session_state["pipeline_errors"]["database"] = "Requirements not available"
                    continue  # non-fatal: keep running other steps
                db_agent = DatabaseAgent(api_key)
                schema_result = db_agent.generate_schema(req)
                if "error" not in schema_result:
                    req = dict(st.session_state.get("requirements_for_review") or {})
                    req["database_schema"] = schema_result
                    st.session_state.requirements_for_review = req
                    st.session_state["pipeline_completed_steps"].append("database")
                    try:
                        save_artifact(session_id, "requirements", req)
                    except Exception:
                        pass
                else:
                    st.session_state["pipeline_errors"]["database"] = schema_result.get("error", "Database schema failed")
                    # non-fatal: continue with other steps

            elif step == "design":
                design_agent = DesignGenerationAgent(api_key)
                design = design_agent.generate_design(req)
                st.session_state.interface_design = design
                st.session_state.requirements_confirmed = True
                if "error" not in design:
                    st.session_state["pipeline_completed_steps"].append("design")
                    try:
                        save_artifact(session_id, "design", design)
                    except Exception:
                        pass
                else:
                    st.session_state["pipeline_errors"]["design"] = design.get("error", "Design failed")

            elif step == "planning":
                plan_agent = PlanningManagerAgent(api_key)
                plan = plan_agent.generate_cycle_plan(req, st.session_state.get("interface_design"))
                st.session_state.cycle_plan = plan
                if "error" not in plan:
                    st.session_state["pipeline_completed_steps"].append("planning")
                    try:
                        save_artifact(session_id, "cycle_plan", plan)
                    except Exception:
                        pass
                else:
                    st.session_state["pipeline_errors"]["planning"] = plan.get("error", "Planning failed")

            elif step == "quality":
                quality_agent = QualityManagerAgent(api_key)
                report = quality_agent.generate_quality_report(
                    req, st.session_state.get("interface_design"), db_schema,
                    st.session_state.get("cycle_plan")
                )
                st.session_state.quality_report = report
                if "error" not in report:
                    st.session_state["pipeline_completed_steps"].append("quality")
                    try:
                        save_artifact(session_id, "quality_report", report)
                    except Exception:
                        pass
                else:
                    st.session_state["pipeline_errors"]["quality"] = report.get("error", "Quality check failed")

            elif step == "support":
                support_agent = SupportManagerAgent(api_key)
                pkg = support_agent.generate_support_package(
                    req,
                    st.session_state.get("interface_design"),
                    db_schema,
                    st.session_state.get("cycle_plan"),
                )
                st.session_state.support_governance = pkg
                if "error" not in pkg:
                    st.session_state["pipeline_completed_steps"].append("support")
                    try:
                        save_artifact(session_id, "support_governance", pkg)
                    except Exception:
                        pass
                else:
                    st.session_state["pipeline_errors"]["support"] = pkg.get("error", "Support package failed")

        except Exception as e:
            st.session_state["pipeline_errors"][step] = str(e)[:200]
            if step == "requirements":
                break  # requirements failure is the only hard stop

    st.session_state["pipeline_running"] = False
    st.session_state["pipeline_step"] = None
    _final_req = st.session_state.get("requirements_for_review")
    if isinstance(_final_req, dict) and "error" not in _final_req:
        st.session_state["trace_baseline"] = copy.deepcopy(_final_req)
    errors = st.session_state.get("pipeline_errors", {})
    if errors:
        # Return partial success — caller decides how to surface per-step errors
        return {
            "ok": len(st.session_state.get("pipeline_completed_steps", [])) > 0,
            "completed_steps": st.session_state.get("pipeline_completed_steps", []),
            "step_errors": errors,
        }
    return {"ok": True, "completed_steps": st.session_state.get("pipeline_completed_steps", [])}


# ----------------------------
# UI SIMULATION (Device HTML)
# ----------------------------
def format_requirements_for_display(data: Dict[str, Any]) -> None:
    """Format and display requirements in Streamlit."""
    if "error" in data:
        st.error(f"❌ {data['error']}")
        if data.get("solution"):
            st.info(f"💡 {data['solution']}")
        if data.get("raw_response"):
            with st.expander("View raw response"):
                st.code(data["raw_response"])
        return
    
    if data.get("model_used"):
        st.caption(f"Model: {data.get('model_used')} • Generated: {data.get('timestamp', 'N/A')}")

    c1, c2 = st.columns([2, 1])
    with c1:
        st.markdown("### 📌 Project")
        st.markdown(f"**{data.get('project_name', 'Unnamed Project')}**")
    with c2:
        features_count = len(data.get("features", []) or [])
        roles_count = len(data.get("user_roles", []) or [])
        m1, m2 = st.columns(2)
        m1.metric("Features", features_count)
        m2.metric("Roles", roles_count)

    st.divider()

    st.markdown("### 🚀 Features")
    feats = data.get("features") or []
    if not feats:
        st.info("No features found. Try providing more detail.")
    else:
        for f in feats:
            fid = f.get("id", "F?")
            name = f.get("name", "Unnamed Feature")
            pr = f.get("priority", "Medium")
            pr_color = {"High": "🔴", "Medium": "🟡", "Low": "🟢"}.get(pr, "⚪")

            with st.expander(f"{pr_color} {fid} • {name}  —  Priority: {pr}"):
                st.markdown(f"**Description**: {f.get('description', '—')}")
                if f.get("user_stories"):
                    st.markdown("**User Stories**")
                    for s in f["user_stories"]:
                        st.write(f"• {s}")
                if f.get("acceptance_criteria"):
                    st.markdown("**Acceptance Criteria**")
                    for a in f["acceptance_criteria"]:
                        st.write(f"✅ {a}")

    st.divider()

    st.markdown("### 🧩 Technical Requirements")
    tech = data.get("technical_requirements") or {}
    if tech:
        a, b = st.columns(2)
        with a:
            if tech.get("platform"):
                st.markdown("**Platform**")
                for p in tech["platform"]:
                    st.write(f"• {p}")
            if tech.get("technologies"):
                st.markdown("**Technologies**")
                for t in tech["technologies"]:
                    st.write(f"• {t}")
        with b:
            if tech.get("frontend"):
                st.markdown("**Frontend**")
                for x in tech["frontend"]:
                    st.write(f"• {x}")
            if tech.get("backend"):
                st.markdown("**Backend**")
                for x in tech["backend"]:
                    st.write(f"• {x}")
            if tech.get("database"):
                st.markdown(f"**Database**: {tech['database']}")
    else:
        st.info("No technical requirements returned.")

    nfrs = [n for n in (data.get("non_functional_requirements") or []) if isinstance(n, dict)]
    if nfrs:
        st.markdown("### 📏 Non-Functional Requirements")
        for n in nfrs:
            st.write(f"• **{n.get('category', 'General')}**: {n.get('requirement', '')}")

    roles = data.get("user_roles") or []
    if roles:
        st.divider()
        st.markdown("### 👥 User Roles")
        cols = st.columns(min(4, len(roles)))
        for i, r in enumerate(roles):
            with cols[i % len(cols)]:
                st.info(f"👤 {r}")


# ----------------------------
# CSS STYLING
# ----------------------------
def inject_css(dark: bool) -> None:
    """Inject custom CSS styling."""
    if dark:
        bg = "#0b1220"
        card = "rgba(255,255,255,0.06)"
        text = "rgba(255,255,255,0.92)"
        muted = "rgba(255,255,255,0.70)"
        border = "rgba(255,255,255,0.10)"
    else:
        bg = "#f8fafc"
        card = "#ffffff"
        text = "#0f172a"
        muted = "#475569"
        border = "rgba(15,23,42,0.10)"

    st.markdown(
        f"""
<style>
/* Emoji fallback fonts (Windows/Linux) */
[data-testid="stMarkdownContainer"], .stButton button, [data-baseweb="tab"] {{
    font-family: "Source Sans", "Source Sans Pro", "Segoe UI", sans-serif, "Segoe UI Emoji", "Apple Color Emoji", "Noto Color Emoji";
}}
/* Increase main content width */
.block-container {{
    max-width: 960px !important;
    margin-left: auto !important;
    margin-right: auto !important;
    padding-left: 0.75rem !important;
    padding-right: 0.75rem !important;
}}

.main {{ background: {bg}; padding-top: 1.2rem; }}

h1, h2, h3, h4 {{ color: {text} !important; letter-spacing: -0.02em; }}
p, li, span, div {{ color: {text}; }}

.hero {{
  border: 1px solid {border};
  background: linear-gradient(135deg, rgba(102,126,234,0.16) 0%, rgba(244,114,182,0.12) 100%);
  border-radius: 18px;
  padding: 18px 18px;
  margin: 8px 0 18px 0;
  box-shadow: 0 4px 14px rgba(0,0,0,0.06);
}}
.hero-title {{ font-size: 2.0rem; font-weight: 900; margin: 0; text-align: center; }}
.hero-sub {{ margin-top: 6px; color: {muted}; font-weight: 500; text-align: center; font-size: 0.95rem; }}

.stTabs [data-baseweb="tab-list"] {{
  gap: 4px;
  background: transparent;
  flex-wrap: nowrap;
  overflow-x: visible;
  padding: 6px 0 10px 0;
  display: flex !important;
}}
.stTabs [data-baseweb="tab"] {{
  flex: 1 1 0 !important;
  min-width: 0 !important;
  border-radius: 999px !important;
  padding: 8px 12px;
  border: 1px solid {border};
  background: {card};
  font-weight: 800;
  font-size: 0.9rem;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  box-shadow: 0 2px 6px rgba(0,0,0,0.04);
  text-align: center;
}}
.stTabs [aria-selected="true"] {{
  background: linear-gradient(135deg, rgba(102,126,234,0.18) 0%, rgba(244,114,182,0.16) 100%);
  box-shadow: 0 3px 10px rgba(0,0,0,0.08);
}}
/* Inner label wrapper must follow the pill so nothing paints square corners. */
.stTabs [data-baseweb="tab"] > div {{
  border-radius: inherit;
}}
/* Round the selection underline and drop the flat divider under the pills. */
.stTabs [data-baseweb="tab-highlight"] {{
  border-radius: 999px;
}}
.stTabs [data-baseweb="tab-border"] {{
  display: none;
}}

.stButton > button {{
  border-radius: 14px;
  font-weight: 900;
  border: 1px solid {border};
  padding: 0.70rem 1.1rem;
}}

.stChatMessage {{ border-radius: 18px; border: 1px solid {border}; }}

.stChatInput {{
  padding: 1rem 0 !important;
}}

.stChatInput > div {{
  background: {card} !important;
  border-radius: 20px !important;
  border: 1.5px solid {border} !important;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.05) !important;
  overflow: hidden !important;
  padding: 0 !important;
}}

.stChatInput > div > div {{
  background: {card} !important;
  padding: 0 !important;
  margin: 0 !important;
}}

.stChatInput > div > div > div {{
  background: {card} !important;
}}

.stChatInput textarea {{
  border-radius: 0 !important;
  border: none !important;
  background: {card} !important;
  padding: 0.875rem 1.125rem !important;
  font-size: 0.95rem !important;
  color: {text} !important;
  line-height: 1.5 !important;
  margin: 0 !important;
}}

.stChatInput textarea::placeholder {{
  color: {muted} !important;
}}

.stChatInput button {{
  border-radius: 12px !important;
  margin-left: 0.5rem !important;
  display: flex !important;
  align-items: center !important;
  justify-content: center !important;
  padding: 0.5rem !important;
}}

.stChatInput button svg {{
  margin: 0 !important;
}}

details {{ border-radius: 16px !important; }}

/* Interaction polish */
.stButton > button, .stDownloadButton > button {{
  transition: transform .12s ease, box-shadow .12s ease;
}}
.stButton > button:hover, .stDownloadButton > button:hover {{
  transform: translateY(-1px);
  box-shadow: 0 4px 12px rgba(0,0,0,0.10);
}}
.stDownloadButton > button {{ border-radius: 14px; font-weight: 800; }}
button:focus-visible, [role="tab"]:focus-visible, summary:focus-visible {{
  outline: 2px solid #667eea !important;
  outline-offset: 2px;
}}
.stTabs [data-baseweb="tab"]:hover {{ border-color: #667eea; }}

/* Palette swatches */
.swatch {{ display:flex; align-items:center; gap:10px; margin:4px 0; font-size:.85rem; }}
.swatch i {{ width:28px; height:28px; border-radius:8px; border:1px solid {border}; flex:none; }}
.swatch code {{ font-size:.8rem; }}

/* Small screens: let tabs scroll instead of truncating labels */
@media (max-width: 640px) {{
  .stTabs [data-baseweb="tab-list"] {{ overflow-x: auto; }}
  .stTabs [data-baseweb="tab"] {{ flex: 0 0 auto !important; padding: 8px 14px; }}
  .hero-title {{ font-size: 1.5rem; }}
}}
@media (prefers-reduced-motion: reduce) {{
  * {{ transition: none !important; }}
}}
</style>
        """,
        unsafe_allow_html=True,
    )


# ----------------------------
# APPLICATION STATE
# ----------------------------
def ensure_state() -> None:
    """Initialize and ensure all session state variables exist."""
    _ensure_agent_imports()
    if "analyzer" not in st.session_state:
        api_key = os.getenv("ANTHROPIC_API_KEY")
        st.session_state.analyzer = RequirementsAnalystAgent() if api_key else None

    # Initialize session ID for prototype persistence
    if "session_id" not in st.session_state:
        st.session_state.session_id = f"session_{int(time.time() * 1000)}"

    # Meter what this visitor costs. Installed here, right after the id they
    # will be billed against exists, and idempotent, so Streamlit re-running
    # the script on every interaction patches nothing twice. The agents are
    # untouched: each still posts its own request and reads its own reply.
    try:
        from core.usage_meter import install as _install_usage_meter
        _install_usage_meter(lambda: st.session_state.get("session_id", ""))
    except Exception:  # noqa: BLE001 -- accounting must not block the app
        pass

    st.session_state.setdefault("dark_mode", False)
    st.session_state.setdefault("language", "en")
    st.session_state.setdefault("chat_history", [])
    st.session_state.setdefault("initial_chat_mode", True)
    st.session_state.setdefault("processing_choice", None)
    st.session_state.setdefault("requirements_for_review", None)
    st.session_state.setdefault("requirements_confirmed", False)
    st.session_state.setdefault("interface_design", None)
    st.session_state.setdefault("generating_design", False)
    st.session_state.setdefault("active_tab", 0)
    st.session_state.setdefault("navigate_to_tab", None)
    st.session_state.setdefault("_nav_pending", False)
    st.session_state.setdefault("cycle_plan", None)
    st.session_state.setdefault("quality_report", None)
    st.session_state.setdefault("support_governance", None)
    st.session_state.setdefault("pipeline_step", None)
    st.session_state.setdefault("pipeline_completed_steps", [])
    st.session_state.setdefault("pipeline_running", False)
    st.session_state.setdefault("pipeline_errors", {})
    st.session_state.setdefault("trace_baseline", None)


def _build_full_export_zip() -> Optional[bytes]:
    """Bundle everything generated so far into one ZIP.

    Specifications at the root, and under ``app/`` whatever the Build tab has
    generated: real source files when the implementation stage has run,
    including the runnable acceptance suite the scaffold now emits, plus the
    list of acceptance criteria that still have no automated check.

    The previous version of this docstring promised "a runnable Express+SQLite
    backend / React frontend scaffold under app/" and the function never
    produced one -- the only thing it wrote under ``app/`` was a test file of
    ``test.todo()`` lines. The scaffold sitting in ``generated_project/app`` is
    a hand-made fixture, untracked and older than the code that supposedly
    emits it. Running the Build tab is what actually fills ``app/`` now.
    """
    req = st.session_state.get("requirements_for_review")
    design = st.session_state.get("interface_design")
    plan = st.session_state.get("cycle_plan")
    quality = st.session_state.get("quality_report")
    support = st.session_state.get("support_governance")

    def ok(d: Any) -> bool:
        return isinstance(d, dict) and "error" not in d

    req_ok = ok(req)
    design_ok = ok(design)
    db_schema = req.get("database_schema") if req_ok else None
    db_schema_ok = isinstance(db_schema, dict) and bool(db_schema.get("tables"))

    files: Dict[str, Any] = {}
    if req_ok:
        files["requirements.json"] = json.dumps(req, indent=2)
        if db_schema_ok:
            files["database_schema.json"] = json.dumps(db_schema, indent=2)
            try:
                from agents.database_agent import DatabaseAgent as _DBA
                _dba = _DBA.__new__(_DBA)
                files["schema_postgresql.sql"] = _dba.generate_ddl(db_schema, dialect="postgresql")
                files["schema_sqlite.sql"] = _dba.generate_ddl(db_schema, dialect="sqlite")
            except Exception:
                pass
    if design_ok:
        files["design.json"] = json.dumps(design, indent=2)
    if ok(plan):
        files["plan.json"] = json.dumps(plan, indent=2)
    if ok(quality):
        files["quality_report.json"] = json.dumps(quality, indent=2)
    if ok(support):
        files["support_package.json"] = json.dumps(support, indent=2)
    if req_ok:
        files["traceability.json"] = json.dumps(build_trace_matrix(req, design, plan), indent=2)
        _cases = generate_test_cases(req)
        if _cases:
            files["test_cases.json"] = json.dumps(_cases, indent=2)
            # Named `.todo.` so nobody mistakes it for the real suite. The
            # runnable assertions are generated by the scaffold at
            # app/backend/test/acceptance.test.js; this file is the list of
            # acceptance criteria that still have no automated check, because
            # a criterion written in prose ("the user sees the matches
            # highlighted") cannot be turned into an assertion without
            # guessing at the UI -- and a guessed assertion that passes is
            # worse than a todo.
            files["app/criteria.todo.js"] = render_test_stubs(_cases)

    if req_ok and (design_ok or db_schema_ok):
        scaffold = build_scaffold_files(req, design if design_ok else None, db_schema if db_schema_ok else None)
        for path, content in scaffold.items():
            files[f"app/{path}"] = content

    if not files:
        return None
    return build_files_zip(files)


# ----------------------------
# MAIN APPLICATION
# ----------------------------
_GREETING_EN = "Hey there! 👋 \n\nWhat's the main idea behind your project? "
_GREETINGS = {_GREETING_EN.strip(), "أهلاً بك! 👋 \n\nما الفكرة الرئيسية وراء مشروعك؟"}


def main() -> None:
    """Main Streamlit application."""
    _ensure_agent_imports()
    st.set_page_config(
        page_title="Requirements Agent",
        page_icon="✨",
        layout="wide",
        initial_sidebar_state="collapsed",
        menu_items={"Get Help": None, "Report a bug": None, "About": "AI-powered requirements → UI design"},
    )

    ensure_state()
    inject_css(st.session_state.dark_mode)

    analyzer: Optional[RequirementsAnalystAgent] = st.session_state.analyzer

    # Output language (agents write in it; the UI and live preview flip to RTL for Arabic)
    _lang_col = st.columns([1, 20, 1])[1].columns([2, 1, 2])[1]
    with _lang_col:
        _code = st.segmented_control(
            "Language / اللغة", list(LANGUAGES), format_func=LANGUAGES.get,
            key="language", label_visibility="collapsed", width="stretch",
        ) or st.session_state.get("_last_language", "en")  # a click on the active option deselects it
        st.session_state["_last_language"] = _code
    st.markdown(
        "<style>.st-key-language{direction:ltr!important;margin:-0.25rem 0 -0.75rem}"
        ".st-key-language [data-baseweb='button-group']{background:linear-gradient(135deg,rgba(102,126,234,.16) 0%,rgba(244,114,182,.12) 100%);"
        "border-radius:12px;padding:3px;gap:2px;border:1px solid rgba(15,23,42,.10);box-shadow:0 4px 14px rgba(0,0,0,.06);width:100%}"
        ".st-key-language button{border:0!important;border-radius:8px!important;background:transparent!important;"
        "color:#1e293b!important;font-size:.8rem!important;font-weight:600;min-height:28px!important;"
        "padding:0 .6rem!important;box-shadow:none!important;transition:all .15s}"
        ".st-key-language button:hover{color:#1e293b!important}"
        ".st-key-language button[aria-checked='true'],.st-key-language button[aria-pressed='true'],"
        ".st-key-language button[kind='segmented_controlActive']{background:#fff!important;color:#1e293b!important;"
        "box-shadow:0 1px 3px rgba(15,23,42,.18)!important}"
        "</style>",
        unsafe_allow_html=True,
    )
    set_language(_code)
    i18n.install()
    _labels: Dict[str, Any] = {}
    if is_rtl():
        _schema = (st.session_state.get("requirements_for_review") or {}).get("database_schema") \
            if isinstance(st.session_state.get("requirements_for_review"), dict) else None
        if isinstance(_schema, dict) and _schema.get("tables"):
            _cache = st.session_state.setdefault("schema_labels", {})
            _k = schema_key(_schema)
            if _k not in _cache:
                with st.spinner("جارٍ ترجمة أسماء الجداول والأعمدة…"):
                    _cache[_k] = arabic_labels(_schema, os.getenv("ANTHROPIC_API_KEY", ""))
            _labels = _cache[_k]
    i18n.set_schema_labels(_labels)
    if is_rtl():
        st.markdown(
            "<style>[data-testid='stMarkdownContainer'], [data-testid='stCaptionContainer'], [data-testid='stAlert'], "
            "[data-testid='stMetric'], [data-testid='stWidgetLabel'], [data-testid='stChatMessage'], textarea, "
            "input, [data-baseweb='tab-list'], [data-testid='stExpander'] summary, [data-testid='stHorizontalBlock'] "
            "{direction: rtl; text-align: right;} .stButton button, code, pre, [data-testid='stSlider'] {direction: ltr;} "
            "[data-testid='stSlider'] [data-testid='stWidgetLabel'] {direction: rtl; text-align: right;}"
            "</style>",
            unsafe_allow_html=True,
        )


    

    # Hero section
    hero_col1, hero_col2, hero_col3 = st.columns([1, 20, 1])
    with hero_col2:
        st.markdown(
            """
            <div class="hero">
            <div class="hero-title">🤖 Requirements Agent</div>
            <div class="hero-sub">Describe your idea in chat → review requirements → get a design, database, plan and more.</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    center = st.columns([1, 20, 1])[1]
    with center:
        (tab_chat, tab_review, tab_design, tab_db, tab_planning,
         tab_quality, tab_impl, tab_support, tab_clients) = st.tabs([
            "💬 Chat", "📋 Review", "🎨 Design", "🗄️ Database",
            "📅 Planning", "✅ Quality", "⚙️ Build", "🎧 Support",
            "🏢 Clients"
        ])

        # Handle prototype persistence events from JavaScript via query params
        # The JS sends postMessage, which we intercept via a hidden component
        query_params = st.query_params
        raw = query_params.get("prototype_event")
        if raw:
            try:
                # Fix: Handle both list and string formats (Streamlit version differences)
                if isinstance(raw, list):
                    raw = raw[0]
                if len(raw) > 4000:
                    raise ValueError("prototype_event too large")
                event_data = json.loads(raw)
                if not isinstance(event_data, dict):
                    raise ValueError("bad prototype_event")
                event_type = event_data.get("type")
                payload = event_data.get("payload", {})
                if not isinstance(payload, dict):
                    raise ValueError("bad prototype_event payload")
                payload = {k: (str(v)[:500] if v is not None else "") for k, v in payload.items()}
                session_id = st.session_state.get("session_id", f"session_{int(time.time() * 1000)}")
                
                if event_type == "prototype_input":
                    save_input(session_id, payload.get("screen", ""), payload.get("field", ""), payload.get("value", ""))
                elif event_type == "prototype_click":
                    save_click(session_id, payload.get("screen", ""), payload.get("button", ""))
                elif event_type == "prototype_navigation":
                    save_navigation(session_id, payload.get("from", ""), payload.get("to", ""))
                
                # Clear the query param to avoid reprocessing
                if "prototype_event" in query_params:
                    st.query_params.pop("prototype_event", None)
            except Exception as e:
                pass  # Silently fail for persistence events

        # Tab navigation - must happen AFTER tabs are created
        # Check multiple navigation flags for reliability
        nav_target = st.session_state.get("navigate_to_tab")
        nav_pending = st.session_state.get("_nav_pending", False)
        nav_target_alt = st.session_state.get("_nav_target")
        
        # Determine which target to use (priority: navigate_to_tab > _nav_target > _nav_pending)
        target = None
        if nav_target is not None:
            target = nav_target
        elif nav_target_alt is not None:
            target = nav_target_alt
        elif nav_pending:
            target = 1  # Default to Review tab (index 1)
        
        if target is not None:
            # Inject navigation JavaScript
            navigate_tabs_js(int(target))
            
            # Clear navigation flags after JS injection (but keep _nav_target for one more cycle)
            if nav_target is not None:
                st.session_state.navigate_to_tab = None
            if nav_pending:
                st.session_state._nav_pending = False
            # Don't clear _nav_target immediately - let it persist for one cycle in case JS needs retry
        elif "app_initialized" not in st.session_state:
            st.session_state.active_tab = 0
            st.session_state.app_initialized = True

        # TAB 1: CHAT
        with tab_chat:
            st.session_state.active_tab = 0

            # Resume. Offered only when there is nothing in this session yet,
            # so it cannot quietly overwrite work in progress.
            if not st.session_state.get("requirements_for_review"):
                _prior = list_sessions(limit=15)
                if _prior:
                    with st.expander(
                        f"↩️ Continue earlier work ({len(_prior)} saved "
                        f"session{'s' if len(_prior) != 1 else ''})",
                        expanded=False,
                    ):
                        st.caption(
                            "Artifacts have always been saved; what was missing "
                            "was a way back to them, because a new session id "
                            "was minted on every start. Resuming copies a "
                            "session's artifacts into this one and leaves the "
                            "original untouched."
                        )

                        def _label(s: Dict[str, Any]) -> str:
                            kinds = ", ".join(s["kinds"]) or "nothing"
                            when = str(s.get("updated_at") or "")[:19]
                            return f"{s['id']}  ·  {when}  ·  {kinds}"

                        _pick = st.selectbox(
                            "Session", options=[s["id"] for s in _prior],
                            format_func=lambda sid: _label(
                                next(s for s in _prior if s["id"] == sid)),
                            key="resume_pick",
                        )
                        if st.button("Resume this session", width="stretch"):
                            _landed = _resume_session(_pick)
                            if _landed:
                                st.success(
                                    "Loaded " + ", ".join(sorted(_landed))
                                    + f" from {_pick}. New work saves under "
                                    f"{st.session_state.session_id}."
                                )
                                st.rerun()
                            else:
                                st.warning(
                                    f"{_pick} holds no artifact this app can load."
                                )
            elif st.session_state.get("resumed_from"):
                st.caption(
                    f"Resumed from {st.session_state.resumed_from} · "
                    f"saving as {st.session_state.session_id}"
                )

            if st.session_state.initial_chat_mode and not st.session_state.chat_history:
                st.session_state.chat_history = [
                    {
                        "role": "assistant",
                        "content": i18n.tr_text(_GREETING_EN),
                    }
                ]
                st.session_state.initial_chat_mode = False
            elif (len(st.session_state.chat_history) == 1 and st.session_state.chat_history[0]["content"].strip() in _GREETINGS):
                # Only the greeting so far: show it in the language chosen now.
                st.session_state.chat_history[0]["content"] = (
                    i18n.tr_text(_GREETING_EN) if is_rtl() else _GREETING_EN)
            
            for msg in st.session_state.chat_history:
                with st.chat_message(msg["role"]):
                    # Strip the [A | B | C] marker from assistant messages — the
                    # bracket text is rendered as buttons below, so showing it in
                    # the bubble would just duplicate the options.
                    display = (
                        strip_choice_block(msg["content"])
                        if msg.get("role") == "assistant"
                        else msg["content"]
                    )
                    st.markdown(display)

            if st.session_state.processing_choice:
                choice = st.session_state.processing_choice
                st.session_state.processing_choice = None
                st.session_state.chat_history.append({"role": "user", "content": choice})
                
                if analyzer and analyzer.api_key:
                    ai = call_chat_assistant(analyzer, st.session_state.chat_history)
                    st.session_state.chat_history.append({"role": "assistant", "content": ai})
                    _save_chat()
                    st.rerun()
                else:
                    st.error("Anthropic API key missing. Add ANTHROPIC_API_KEY to .env")

            last = st.session_state.chat_history[-1]["content"] if st.session_state.chat_history else ""
            parsed = parse_choice_block(last)
            has_choices = parsed is not None

            if has_choices:
                _, choices = parsed
                st.caption("Choose one option to continue 👇")
                cols = st.columns(min(4, len(choices)))
                for i, c in enumerate(choices):
                    with cols[i % len(cols)]:
                        if st.button(c, key=f"mc_{i}", width="stretch"):
                            st.session_state.processing_choice = c
                            st.rerun()

            if not has_choices:
                prompt = st.chat_input("Type your message…")
                if prompt:
                    st.session_state.chat_history.append({"role": "user", "content": prompt})
                    
                    if analyzer and analyzer.api_key:
                        ai = call_chat_assistant(analyzer, st.session_state.chat_history)
                        st.session_state.chat_history.append({"role": "assistant", "content": ai})
                        _save_chat()
                        st.rerun()
                    else:
                        st.error("Anthropic API key missing. Add ANTHROPIC_API_KEY to .env")
            
            if len(st.session_state.chat_history) > 3:
                st.divider()
                if st.button("✨ Turn this conversation into structured Requirements", type="primary", width="stretch"):
                    convo = "\n".join([f"{m['role']}: {m['content']}" for m in st.session_state.chat_history])

                    with st.spinner("🔄 Analyzing requirements…"):
                        result = analyzer.analyze_requirements(convo, max_retries=1)

                    st.session_state.requirements_for_review = result
                    st.session_state.requirements_confirmed = False

                    ok = (
                        isinstance(result, dict)
                        and "error" not in result
                        and (result.get("project_name") or (isinstance(result.get("features"), list) and len(result["features"]) > 0))
                    )

                    if not ok:
                        st.warning("⚠️ Requirements were not generated correctly. Open Review tab to see raw output/errors.")
                        st.session_state.navigate_to_tab = 1
                        st.session_state._nav_pending = True
                        st.session_state._nav_target = 1
                        st.rerun()
                    else:
                        try:
                            version = save_artifact(st.session_state.session_id, "requirements", result)
                            if version > 0:
                                st.caption(f"💾 Saved requirements (v{version})")
                        except Exception:
                            pass

                        st.success("✅ Requirements generated — review them before continuing.")

                        st.session_state.navigate_to_tab = 1
                        st.session_state._nav_pending = True
                        st.session_state._nav_target = 1
                        st.rerun()
        
        # TAB 2: REVIEW
        with tab_review:
            st.session_state.active_tab = 1

            if st.session_state.requirements_for_review:
                st.markdown("## 📋 Review Requirements")
                req_data = st.session_state.requirements_for_review
                
                # Check if it's a valid requirements dict or an error
                if isinstance(req_data, dict):
                    format_requirements_for_display(req_data)
                else:
                    st.error(f"❌ Invalid requirements data: {type(req_data)}")
                    st.json(req_data)
                
                st.divider()
                
                c1, c2 = st.columns(2)
                with c1:
                    if st.button("✏️ Continue Chat", width="stretch"):
                        st.session_state.navigate_to_tab = 0
                        st.session_state._nav_pending = True
                        st.session_state._nav_target = 0
                        st.rerun()
                with c2:
                    json_str = json.dumps(st.session_state.requirements_for_review, indent=2)
                    st.download_button(
                        "📥 Download Requirements JSON",
                        data=json_str,
                        file_name="requirements.json",
                        mime="application/json",
                        width="stretch",
                    )
                st.divider()
                st.caption("Central orchestrator (Project Manager Agent) runs Requirements → Database → Design → Planning → Quality → Support and stores artifacts.")
                if st.button("Confirm requirements", type="primary", key="run_full_pipeline", width="stretch"):
                    if not analyzer or not analyzer.api_key:
                        st.error("Anthropic API key missing. Add ANTHROPIC_API_KEY to your .env file.")
                    else:
                        with st.spinner("Project Manager Agent orchestrating pipeline…"):
                            out = run_full_pipeline(analyzer.api_key, st.session_state.session_id)
                        completed = out.get("completed_steps", [])
                        step_errors = out.get("step_errors", {})
                        if completed:
                            st.success(f"Pipeline finished. Completed: {', '.join(completed)}.")
                        for step_name, err_msg in step_errors.items():
                            st.warning(f"⚠️ {step_name.capitalize()} step failed: {err_msg}")
                        if not completed and not step_errors:
                            st.info("No steps were run.")

                        # Land on Design once the pipeline has produced one: it is
                        # the artifact a user actually wants to look at, and the
                        # design step is what sets requirements_confirmed, which
                        # gates that tab. If design failed, stay on Review so the
                        # error stays visible rather than navigating to an empty tab.
                        if "design" in completed:
                            st.session_state.navigate_to_tab = 2
                            st.session_state._nav_pending = True
                            st.session_state._nav_target = 2
                        st.rerun()

                full_zip = _build_full_export_zip()
                if full_zip:
                    st.download_button(
                        "📦 Download project (.zip)",
                        data=full_zip,
                        file_name="generated_project.zip",
                        mime="application/zip",
                        width="stretch",
                        key="download_full_project",
                    )
                    st.caption(
                        "Includes requirements, database schema/DDL, design, plan, quality report, and support "
                        "package as JSON/SQL — plus, under app/, an actual runnable Express+SQLite backend and "
                        "React (Vite) frontend scaffolded from your specific tables and screens. "
                        "Run `npm install` in app/backend/ and app/frontend/ to try it."
                    )
            else:
                st.info("No requirements yet. Generate them from the Chat tab.")

        # TAB 3: DESIGN
        with tab_design:
            st.session_state.active_tab = 2

            if not st.session_state.requirements_confirmed:
                st.info("Confirm requirements first (Review tab).")
            else:
                if st.session_state.generating_design and analyzer and analyzer.api_key:
                    with st.spinner("🎨 Generating UI/UX design... This may take 30-60 seconds..."):
                        try:
                            design_agent = DesignGenerationAgent(analyzer.api_key)
                            design = design_agent.generate_design(st.session_state.requirements_for_review)
                            st.session_state.interface_design = design
                            st.session_state.generating_design = False
                            if "error" not in design:
                                st.success("✅ Design generated successfully!")
                                # Save design as versioned artifact (Chef-style)
                                try:
                                    version = save_artifact(st.session_state.session_id, "design", design)
                                    if version > 0:
                                        st.caption(f"💾 Saved design (v{version})")
                                except Exception:
                                    pass  # Fail silently to keep UX smooth
                            st.rerun()
                        except Exception as e:
                            st.error(f"❌ Error generating design: {str(e)}")
                            st.session_state.interface_design = {
                                "error": f"Error generating design: {str(e)}",
                                "solution": "Please try again or check your API key configuration."
                            }
                            st.session_state.generating_design = False
                            st.rerun()
                elif st.session_state.generating_design:
                    if not analyzer:
                        st.error("❌ Analyzer not initialized. Please check your configuration.")
                        st.session_state.generating_design = False
                    elif not analyzer.api_key:
                        st.error("❌ Anthropic API key missing. Add ANTHROPIC_API_KEY to your .env file")
                        st.session_state.generating_design = False
                
                design = st.session_state.interface_design
                if not design:
                    st.warning("No design generated yet.")
                elif "error" in design:
                    st.error(design["error"])
                    if design.get("solution"):
                        st.info(f"💡 {design['solution']}")
                    
                    # Show detailed debugging information for JSON parsing errors
                    if design.get("parse_error"):
                        with st.expander("🔍 Parse Error Details", expanded=True):
                            st.error(f"**Parse Error:** {design['parse_error']}")
                            if design.get("json_error"):
                                st.warning(f"**JSON Error:** {design['json_error']}")
                    
                    if design.get("raw_response"):
                        with st.expander("📄 Raw Response (for debugging)", expanded=False):
                            st.code(design["raw_response"], language="text")
                    
                    if design.get("extracted_content"):
                        with st.expander("📝 Extracted Content", expanded=False):
                            st.code(design["extracted_content"], language="text")
                    
                    if design.get("extracted_json"):
                        with st.expander("🔧 Extracted JSON (attempted)", expanded=False):
                            st.code(design["extracted_json"], language="json")
                    
                    if design.get("design_text"):
                        with st.expander("Raw design output"):
                            st.code(design["design_text"])
                    
                    if design.get("raw_error"):
                        with st.expander("Technical details"):
                            st.code(design["raw_error"])
                else:
                    # Debug: Show design structure if screens are empty
                    screens = design.get("screens") if isinstance(design.get("screens"), list) else []
                    has_components = any(
                        (isinstance(s.get("key_components"), list) and len(s.get("key_components", [])) > 0) or
                        (isinstance(s.get("components"), list) and len(s.get("components", [])) > 0) or
                        (isinstance(s.get("ui_components"), list) and len(s.get("ui_components", [])) > 0)
                        for s in screens if isinstance(s, dict)
                    )
                    if not screens or not has_components:
                        with st.expander("🔍 Debug: Design Structure", expanded=True):
                            st.json({
                                "has_screens": bool(screens),
                                "screens_count": len(screens) if screens else 0,
                                "has_ui_components": bool(design.get("ui_components")),
                                "ui_components_count": len(design.get("ui_components", [])) if isinstance(design.get("ui_components"), list) else 0,
                                "screens_detail": [{
                                    "name": s.get("name", "Unknown"),
                                    "keys": list(s.keys()) if isinstance(s, dict) else [],
                                    "has_key_components": bool(s.get("key_components")),
                                    "key_components_count": len(s.get("key_components", [])) if isinstance(s.get("key_components"), list) else 0,
                                    "has_components": bool(s.get("components")),
                                    "components_count": len(s.get("components", [])) if isinstance(s.get("components"), list) else 0,
                                    "has_ui_components": bool(s.get("ui_components")),
                                    "ui_components_count": len(s.get("ui_components", [])) if isinstance(s.get("ui_components"), list) else 0,
                                } for s in screens[:5]] if screens else [],
                                "design_keys": list(design.keys())
                            })
                    
                    st.markdown("## 🎨 Visual Prototype")

                    left, mid, right = st.columns([1, 2, 1])
                    with mid:
                        device = st.radio("Device view", ["💻 Desktop", "📱 Mobile"], horizontal=True)
                        is_mobile = "Mobile" in device

                    screens = design.get("screens") if isinstance(design.get("screens"), list) else []
                    screen_names = [safe_str(s.get("name"), f"Screen {i+1}") for i, s in enumerate(screens)]
                    selected_index = 0
                    if screen_names:
                        selected_name = st.selectbox("Select screen", screen_names)
                        selected_index = screen_names.index(selected_name)

                    st.divider()

                    sim_tab, spec_tab = st.tabs(["👁️ Live Preview", "📋 Design Specs"])

                    colors = design.get("color_scheme", {}) or {}
                    # Default color palette if not provided
                    default_colors = {
                        "primary": "#667eea",
                        "secondary": "#f472b6",
                        "accent": "#8b5cf6",
                        "surface": "#ffffff",
                        "background": "#f8fafc",
                        "text_primary": "#0f172a",
                        "text": "#0f172a",
                        "error": "#ef4444",
                        "success": "#10b981",
                        "warning": "#f59e0b"
                    }
                    # Merge defaults with actual colors (actual colors take precedence)
                    colors = {**default_colors, **colors}
                    primary_hex = extract_hex(colors.get("primary"), "#667eea")
                    secondary_hex = extract_hex(colors.get("secondary"), "#f472b6")

                    with sim_tab:
                        html = build_device_html(
                            design=design,
                            is_mobile=is_mobile,
                            primary_hex=primary_hex,
                            secondary_hex=secondary_hex,
                            colors={
                                "background": extract_hex(colors.get("background"), "#f6f7fb"),
                                "surface": extract_hex(colors.get("surface"), "#ffffff"),
                                "text": extract_hex(colors.get("text_primary") or colors.get("text"), "#0f172a"),
                            },
                            screen_index=selected_index,
                            bridge=build_prototype_bridge(
                                st.session_state.get("requirements_for_review"),
                                design,
                                st.session_state.get("cycle_plan"),
                            ),
                        )
                        st.iframe(html, height=780 if is_mobile else 720, width="stretch")

                    with spec_tab:
                        st.markdown("### 📐 Overview")
                        st.info(design.get("design_overview", "—"))

                        st.markdown("### 🎨 Color Palette")
                        swatches = [
                            ("Primary", extract_hex(colors.get("primary"), "#667eea")),
                            ("Secondary", extract_hex(colors.get("secondary"), "#f472b6")),
                            ("Accent", extract_hex(colors.get("accent"), "#8b5cf6")),
                            ("Surface", extract_hex(colors.get("surface"), "#ffffff")),
                            ("Background", extract_hex(colors.get("background"), "#f8fafc")),
                            ("Text", extract_hex(colors.get("text_primary") or colors.get("text"), "#0f172a")),
                            ("Error", extract_hex(colors.get("error"), "#ef4444")),
                            ("Success", extract_hex(colors.get("success"), "#10b981")),
                            ("Warning", extract_hex(colors.get("warning"), "#f59e0b")),
                        ]
                        sw_cols = st.columns(3)
                        for i, (label, hexv) in enumerate(swatches):
                            with sw_cols[i % 3]:
                                st.markdown(
                                    f'<div class="swatch"><i style="background:{_h(hexv)}"></i>'
                                    f'<span>{label}</span><code>{_h(hexv)}</code></div>',
                                    unsafe_allow_html=True,
                                )

                        st.divider()

                        st.markdown("### ✍️ Typography")
                        typo = design.get("typography", {}) or {}
                        st.write(f"**Font family:** {typo.get('font_family','—')}")
                        st.write(f"**Heading font:** {typo.get('heading_font','—')}")
                        st.write(f"**Body font:** {typo.get('body_font','—')}")
                        if typo.get("sizes"):
                            st.markdown("**Sizes**")
                            st.json(typo["sizes"])
                        if typo.get("weights"):
                            st.markdown("**Weights**")
                            st.json(typo["weights"])

                        st.divider()

                        st.markdown("### 🧭 Navigation")
                        st.json(design.get("navigation", {}))

                        st.markdown("### 🧱 UI Components")
                        if isinstance(design.get("ui_components"), list):
                            for comp in design["ui_components"][:8]:
                                if isinstance(comp, dict):
                                    comp_name = comp.get('name', 'Component')
                                    comp_type = comp.get('type', '—')
                                    with st.expander(f"{comp_name} • {comp_type}"):
                                        st.json(comp)
                                else:
                                    # Handle case where comp is a string or other type
                                    with st.expander(f"Component • {type(comp).__name__}"):
                                        st.write(comp)

                        st.markdown("### 📱 Responsive & Accessibility")
                        st.write(design.get("responsive_design", "—"))
                        st.write(design.get("accessibility", "—"))

                        st.markdown("### ✨ Animations & Icons")
                        st.write(design.get("animations", "—"))
                        st.write(design.get("icons", "—"))

                    st.divider()
                    st.download_button(
                        "📥 Download Design JSON",
                        data=json.dumps(design, indent=2),
                        file_name="design.json",
                        mime="application/json",
                        width="stretch",
                    )

        # TAB 4: DATABASE
        with tab_db:
            st.session_state.active_tab = 3
            
            # Use unified db.py for domain tables
            try:
                from db import (
                    create_table_from_schema, table_exists, list_domain_tables,
                    fetch_objects, insert_object, get_table_columns,
                    count_rows, get_database_url,
                    register_project_table, list_project_tables, drop_domain_tables
                )
                DB_AVAILABLE = True
            except ImportError:
                DB_AVAILABLE = False
                def list_domain_tables(): return []
                def fetch_objects(*args, **kwargs): return []
                def insert_object(*args, **kwargs): pass
                def get_table_columns(*args): return []
                def create_table_from_schema(*args, **kwargs): return False, "Database not available"
                def table_exists(*args): return False
                def count_rows(*args): return -1
                def get_database_url(): return ""
                def register_project_table(*args, **kwargs): pass
                def list_project_tables(*args): return []
                def drop_domain_tables(*args): return 0

            _TABULAR_EXTS = (".csv", ".tsv", ".json", ".jsonl", ".ndjson", ".xlsx", ".xls", ".parquet")
            _MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024  # 200 MB, matching Streamlit's upload cap

            def _detect_format(name: str) -> str:
                """Infer a tabular format from a filename or URL path."""
                lowered = (name or "").lower().split("?")[0].split("#")[0]
                for ext in _TABULAR_EXTS:
                    if lowered.endswith(ext):
                        return ext.lstrip(".")
                return ""

            def _read_tabular(raw: bytes, fmt: str):
                """Parse raw file bytes into a list of row dicts. Returns (rows, error)."""
                import io

                fmt = (fmt or "").lower()
                try:
                    if PANDAS_AVAILABLE:
                        buf = io.BytesIO(raw)
                        if fmt == "csv":
                            df = pd.read_csv(buf)
                        elif fmt == "tsv":
                            df = pd.read_csv(buf, sep="\t")
                        elif fmt in ("jsonl", "ndjson"):
                            df = pd.read_json(buf, lines=True)
                        elif fmt == "json":
                            df = pd.read_json(buf)
                        elif fmt in ("xlsx", "xls"):
                            df = pd.read_excel(buf)
                        elif fmt == "parquet":
                            df = pd.read_parquet(buf)
                        else:
                            return None, f"Unsupported format '{fmt}'. Supported: {', '.join(_TABULAR_EXTS)}."
                        df = df.where(pd.notnull(df), None)
                        return df.to_dict(orient="records"), None

                    # Fallback without pandas: stdlib handles the two text formats.
                    text = raw.decode("utf-8", errors="replace")
                    if fmt in ("csv", "tsv"):
                        import csv as _csv
                        reader = _csv.DictReader(io.StringIO(text), delimiter="\t" if fmt == "tsv" else ",")
                        return list(reader), None
                    if fmt in ("json", "jsonl", "ndjson"):
                        if fmt == "json":
                            data = json.loads(text)
                            if isinstance(data, dict):
                                data = data.get("data") or data.get("rows") or [data]
                        else:
                            data = [json.loads(ln) for ln in text.splitlines() if ln.strip()]
                        rows = [r for r in data if isinstance(r, dict)]
                        return rows, (None if rows else "No object rows found in the JSON.")
                    return None, f"pandas is required to read '{fmt}' files."
                except Exception as e:
                    return None, str(e)[:300]

            def _infer_columns(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
                """Infer a column schema from sample row dicts (scans up to 200 rows)."""
                sample = rows[:200]
                names: List[str] = []
                for r in sample:
                    for k in r.keys():
                        if k not in names:
                            names.append(k)

                columns = []
                for name in names:
                    values = [r.get(name) for r in sample if r.get(name) is not None]
                    if any(isinstance(v, (dict, list)) for v in values):
                        ctype = "json"
                    elif values and all(isinstance(v, bool) for v in values):
                        ctype = "boolean"
                    elif values and all(isinstance(v, int) and not isinstance(v, bool) for v in values):
                        ctype = "bigint"
                    elif values and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values):
                        ctype = "float"
                    else:
                        ctype = "text"
                    columns.append({
                        "name": str(name), "type": ctype, "pk": False, "nullable": True,
                        "unique": False, "default": None, "notes": None,
                    })
                return columns

            def _import_rows(table_name: str, columns: List[Dict[str, Any]],
                             rows: List[Dict[str, Any]], purpose: str, assumption: str) -> None:
                """Shared tail for every import path: register the table in the schema,
                create it, insert the rows, and report the result."""
                new_table = {
                    "name": table_name, "purpose": purpose,
                    "columns": columns, "indexes": [], "relationships": [],
                }
                _merge_table_into_schema(new_table, assumption)

                created, create_err = create_table_from_schema(table_name, columns)
                if not created and "already exists" not in (create_err or "").lower():
                    st.warning(f"Schema saved, but table creation failed: {create_err}")
                    return
                register_project_table(st.session_state.session_id, table_name, purpose)

                col_names = [c["name"] for c in columns]
                json_cols = {c["name"] for c in columns if c["type"] == "json"}
                inserted, failed = 0, 0
                bar = st.progress(0.0, text="Inserting rows…")
                for i, row in enumerate(rows):
                    payload = {}
                    for cname in col_names:
                        val = row.get(cname)
                        if cname in json_cols or isinstance(val, (dict, list)):
                            val = json.dumps(val, ensure_ascii=False, default=str) if val is not None else None
                        elif val is not None and not isinstance(val, (str, int, float, bool)):
                            val = str(val)
                        payload[cname] = val
                    try:
                        insert_object(table_name, payload)
                        inserted += 1
                    except Exception:
                        failed += 1
                    if i % 25 == 0:
                        bar.progress(min((i + 1) / len(rows), 1.0), text="Inserting rows…")
                bar.empty()

                st.success(f"✅ Imported {inserted} row(s) into `{table_name}` ({len(columns)} columns).")
                if failed:
                    st.warning(f"{failed} row(s) could not be inserted.")
                st.session_state["db_show_import_form"] = False
                st.rerun()

            _HF_ROWS_API = "https://datasets-server.huggingface.co"

            def _hf_list_splits(dataset_id: str):
                """List available (config, split) pairs for a Hugging Face dataset."""
                try:
                    resp = requests.get(
                        f"{_HF_ROWS_API}/splits", params={"dataset": dataset_id.strip()}, timeout=30
                    )
                    if resp.status_code != 200:
                        return None, f"Hugging Face returned {resp.status_code}. Check the dataset ID is correct and public."
                    splits = resp.json().get("splits") or []
                    if not splits:
                        return None, "No splits found for this dataset."
                    return [(s.get("config"), s.get("split")) for s in splits], None
                except Exception as e:
                    return None, str(e)[:300]

            def _hf_type_to_sql(feature_type: Any) -> str:
                """Map a Hugging Face feature dtype to a schema type our DDL understands.
                Nested/complex features (lists, dicts, audio, images) are stored as JSON text."""
                if not isinstance(feature_type, dict) or feature_type.get("_type") != "Value":
                    return "json"
                dtype = str(feature_type.get("dtype", "")).lower()
                if dtype.startswith(("int8", "int16", "int32", "uint8", "uint16")):
                    return "int"
                if dtype.startswith(("int64", "uint32", "uint64")):
                    return "bigint"
                if dtype.startswith(("float", "double")):
                    return "float"
                if dtype == "bool":
                    return "boolean"
                return "text"

            def _hf_fetch(dataset_id: str, config: str, split: str, max_rows: int, progress=None):
                """Fetch up to max_rows from a Hugging Face dataset via the datasets-server
                REST API (no `datasets` package required). Returns (columns, rows, error)."""
                dataset_id = dataset_id.strip()
                columns, rows = None, []
                page_size = 100
                try:
                    while len(rows) < max_rows:
                        resp = requests.get(
                            f"{_HF_ROWS_API}/rows",
                            params={
                                "dataset": dataset_id, "config": config, "split": split,
                                "offset": len(rows), "length": min(page_size, max_rows - len(rows)),
                            },
                            timeout=60,
                        )
                        if resp.status_code != 200:
                            return None, None, f"Hugging Face returned {resp.status_code} while fetching rows."
                        payload = resp.json()

                        if columns is None:
                            columns = [
                                {
                                    "name": f.get("name", ""),
                                    "type": _hf_type_to_sql(f.get("type")),
                                    "pk": False, "nullable": True, "unique": False,
                                    "default": None, "notes": None,
                                }
                                for f in (payload.get("features") or []) if f.get("name")
                            ]
                            if not columns:
                                return None, None, "Could not determine the dataset's columns."

                        page = payload.get("rows") or []
                        if not page:
                            break
                        rows.extend(r.get("row", {}) for r in page)
                        if progress:
                            progress(min(len(rows) / max_rows, 1.0))
                        if len(page) < page_size:
                            break
                    return columns, rows[:max_rows], None
                except Exception as e:
                    return None, None, str(e)[:300]

            def _sanitize_table_name(raw: str) -> str:
                """Turn a dataset id like 'Buraaq/quran-md-ayahs' into a safe table name."""
                base = raw.strip().split("/")[-1]
                cleaned = "".join(ch if ch.isalnum() else "_" for ch in base).strip("_").lower()
                return cleaned or "imported_dataset"

            def _introspect_sqlite_fallback(url: str):
                """Introspect a sqlite:// URL with the stdlib sqlite3 module (used when
                SQLAlchemy isn't installed — mirrors db/db_service.py's own fallback)."""
                import sqlite3
                path = url.split("sqlite:///")[-1] if "sqlite:///" in url else url.split("sqlite://")[-1]
                if not path:
                    return None, "Could not parse a file path from the sqlite URL."
                try:
                    conn = sqlite3.connect(path)
                    cur = conn.cursor()
                    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
                    table_names = [r[0] for r in cur.fetchall()]
                    tables = []
                    for tname in table_names:
                        cur.execute(f'PRAGMA table_info("{tname}")')
                        cols = []
                        for _, cname, ctype, notnull, dflt, pk in cur.fetchall():
                            cols.append({
                                "name": cname,
                                "type": (ctype or "text").lower(),
                                "pk": bool(pk),
                                "nullable": not bool(notnull),
                                "unique": False,
                                "default": dflt,
                                "notes": None,
                            })
                        cur.execute(f'PRAGMA foreign_key_list("{tname}")')
                        rels = [
                            {"type": "many-to-one", "to_table": row[2], "fk": row[3], "ref": row[4] or "id", "notes": None}
                            for row in cur.fetchall()
                        ]
                        tables.append({
                            "name": tname, "purpose": "Imported from existing database",
                            "columns": cols, "indexes": [], "relationships": rels,
                        })
                    conn.close()
                    return tables, None
                except Exception as e:
                    return None, str(e)[:300]

            def _introspect_database_url(url: str):
                """Introspect a database URL's schema, preferring SQLAlchemy and falling
                back to sqlite3 for sqlite:// URLs when SQLAlchemy isn't installed."""
                url = url.strip()
                blocked = check_database_url(url)
                if blocked:
                    return None, blocked
                try:
                    from sqlalchemy import create_engine, inspect as _sa_inspect
                except ImportError:
                    if url.startswith("sqlite:"):
                        return _introspect_sqlite_fallback(url)
                    return None, "SQLAlchemy is not installed, so only sqlite:// URLs can be imported directly."

                try:
                    engine = create_engine(url)
                    inspector = _sa_inspect(engine)
                    tables = []
                    for tname in inspector.get_table_names():
                        pk_cols = set(
                            (inspector.get_pk_constraint(tname) or {}).get("constrained_columns") or []
                        )
                        cols = []
                        for col in inspector.get_columns(tname):
                            cols.append({
                                "name": col["name"],
                                "type": str(col["type"]).lower(),
                                "pk": col["name"] in pk_cols,
                                "nullable": bool(col.get("nullable", True)),
                                "unique": False,
                                "default": str(col["default"]) if col.get("default") is not None else None,
                                "notes": None,
                            })
                        rels = []
                        for fk in inspector.get_foreign_keys(tname):
                            if fk.get("constrained_columns") and fk.get("referred_table"):
                                rels.append({
                                    "type": "many-to-one",
                                    "to_table": fk["referred_table"],
                                    "fk": fk["constrained_columns"][0],
                                    "ref": (fk.get("referred_columns") or ["id"])[0],
                                    "notes": None,
                                })
                        tables.append({
                            "name": tname, "purpose": "Imported from existing database",
                            "columns": cols, "indexes": [], "relationships": rels,
                        })
                    engine.dispose()
                    return tables, None
                except Exception as e:
                    return None, str(e)[:300]

            def _merge_table_into_schema(new_table: Dict[str, Any], assumption: str = "") -> Dict[str, Any]:
                """Add (or replace) a table in the session's database_schema and persist it."""
                req_local = st.session_state.get("requirements_for_review")
                if not isinstance(req_local, dict) or "error" in req_local:
                    req_local = {"project_name": new_table["name"]}
                schema = req_local.get("database_schema") or {"tables": [], "assumptions": []}
                schema["tables"] = [
                    t for t in (schema.get("tables") or []) if t.get("name") != new_table["name"]
                ] + [new_table]
                if assumption:
                    schema["assumptions"] = list(dict.fromkeys((schema.get("assumptions") or []) + [assumption]))
                req_local["database_schema"] = schema
                st.session_state.requirements_for_review = req_local
                try:
                    save_artifact(st.session_state.session_id, "requirements", req_local)
                except Exception:
                    pass
                return req_local

            # --- Dataset source actions: create a new dataset from scratch, or
            # import an existing dataset (database URL or Hugging Face dataset) ---
            col_create_ds, col_import_ds = st.columns(2)
            with col_create_ds:
                if st.button("🆕 Create Dataset", key="db_create_dataset_btn", width="stretch"):
                    st.session_state["db_show_create_form"] = not st.session_state.get("db_show_create_form", False)
                    st.session_state["db_show_import_form"] = False
            with col_import_ds:
                if st.button("🔗 Import Existing Dataset", key="db_import_dataset_btn", width="stretch"):
                    st.session_state["db_show_import_form"] = not st.session_state.get("db_show_import_form", False)
                    st.session_state["db_show_create_form"] = False

            _COL_TYPE_OPTIONS = [
                "uuid", "int", "bigint", "varchar", "text", "timestamp",
                "boolean", "json", "float", "decimal",
            ]
            _TYPE_ALIASES = {
                "integer": "int", "serial": "int", "smallint": "int",
                "bigserial": "bigint", "string": "varchar", "char": "varchar",
                "datetime": "timestamp", "date": "timestamp", "time": "timestamp",
                "bool": "boolean", "jsonb": "json", "double": "float", "real": "float",
                "numeric": "decimal",
            }
            _MAX_FORM_COLS = 50

            def _nearest_col_type(raw: Any) -> str:
                """Snap a schema type (e.g. 'VARCHAR(255)', 'jsonb') to a dropdown option."""
                base = str(raw or "text").lower().split("(")[0].strip()
                if base in _COL_TYPE_OPTIONS:
                    return base
                return _TYPE_ALIASES.get(base, "text")

            if st.session_state.get("db_show_create_form"):
                st.markdown("### 🆕 Create New Dataset")

                # Tables the Database Agent derived from the requirements — pick one to
                # prefill the form instead of typing every column by hand.
                _req_now = st.session_state.get("requirements_for_review")
                agent_tables = []
                if isinstance(_req_now, dict) and "error" not in _req_now:
                    agent_tables = [
                        t for t in ((_req_now.get("database_schema") or {}).get("tables") or [])
                        if isinstance(t, dict) and t.get("name")
                    ]

                blank_label = "✏️ Blank (define columns myself)"
                source_table: Optional[Dict[str, Any]] = None
                if agent_tables:
                    choice = st.selectbox(
                        "Start from",
                        [blank_label] + [t["name"] for t in agent_tables],
                        key="db_create_source_choice",
                        help="Tables the Database Agent designed from your requirements. "
                             "Pick one to prefill the form, then edit before creating.",
                    )
                    if choice != blank_label:
                        source_table = next((t for t in agent_tables if t["name"] == choice), None)
                        if source_table and source_table.get("purpose"):
                            st.caption(f"📋 {source_table['purpose']}")
                else:
                    st.caption(
                        "No Database Agent schema yet — generate requirements from the Chat tab "
                        "to pick from agent-designed tables here. Define columns manually below."
                    )

                # Widget keys are namespaced by the chosen source so that switching the
                # selection re-instantiates the inputs with that table's values as defaults.
                # (Assigning to widget state directly would fight Streamlit's own bookkeeping.)
                src_cols = [
                    c for c in ((source_table or {}).get("columns") or [])
                    if isinstance(c, dict) and c.get("name")
                ][:_MAX_FORM_COLS]
                slug = _sanitize_table_name(source_table["name"]) if source_table else "blank"

                with st.form("create_dataset_form", clear_on_submit=False):
                    new_table_name = st.text_input(
                        "Table name", value=(source_table or {}).get("name", ""),
                        key=f"new_table_name_{slug}", placeholder="e.g. customers",
                    )
                    num_cols = st.number_input(
                        "Number of columns", min_value=1, max_value=_MAX_FORM_COLS,
                        value=max(len(src_cols), 1) if src_cols else 3,
                        key=f"new_table_num_cols_{slug}",
                    )
                    st.caption("Define each column. Leave a column name blank to skip it.")

                    new_columns = []
                    for i in range(int(num_cols)):
                        d = src_cols[i] if i < len(src_cols) else {}
                        c1, c2, c3, c4 = st.columns([2, 2, 1, 1])
                        with c1:
                            cname = st.text_input(
                                "Name", value=d.get("name", ""), key=f"new_col_name_{slug}_{i}",
                                label_visibility="collapsed" if i else "visible",
                            )
                        with c2:
                            ctype = st.selectbox(
                                "Type", _COL_TYPE_OPTIONS,
                                index=_COL_TYPE_OPTIONS.index(_nearest_col_type(d.get("type"))) if d else 0,
                                key=f"new_col_type_{slug}_{i}",
                                label_visibility="collapsed" if i else "visible",
                            )
                        with c3:
                            cpk = st.checkbox("PK", value=bool(d.get("pk")), key=f"new_col_pk_{slug}_{i}")
                        with c4:
                            cnull = st.checkbox(
                                "Nullable", value=bool(d.get("nullable", True)),
                                key=f"new_col_null_{slug}_{i}",
                            )
                        new_columns.append({
                            "name": cname.strip(), "type": ctype, "pk": cpk, "nullable": cnull,
                            "unique": d.get("unique", False), "default": d.get("default"),
                            "notes": d.get("notes"),
                        })

                    submitted_create = st.form_submit_button("Create Dataset", type="primary", width="stretch")
                    if submitted_create:
                        valid_columns = [c for c in new_columns if c["name"]]
                        if not new_table_name.strip():
                            st.error("Table name is required.")
                        elif not valid_columns:
                            st.error("Add at least one column.")
                        else:
                            if not any(c["pk"] for c in valid_columns):
                                valid_columns.insert(0, {
                                    "name": "id", "type": "uuid", "pk": True, "nullable": False,
                                    "unique": False, "default": None, "notes": "Auto-added primary key",
                                })
                            # Carry over the agent's own metadata when this row started
                            # life as a Database Agent table and kept its name.
                            source = next(
                                (t for t in agent_tables if t.get("name") == new_table_name.strip()), None
                            )
                            new_table = {
                                "name": new_table_name.strip(),
                                "purpose": (source or {}).get("purpose") or "Manually created dataset",
                                "columns": valid_columns,
                                "indexes": (source or {}).get("indexes") or [],
                                "relationships": (source or {}).get("relationships") or [],
                            }
                            _merge_table_into_schema(new_table)

                            created, err = create_table_from_schema(new_table["name"], valid_columns)
                            if created:
                                register_project_table(
                                    st.session_state.session_id, new_table["name"], new_table["purpose"]
                                )
                                st.success(f"✅ Dataset '{new_table['name']}' created!")
                            else:
                                st.warning(f"Schema saved, but table creation failed: {err}")

                            st.session_state["db_show_create_form"] = False
                            st.rerun()

            if st.session_state.get("db_show_import_form"):
                st.markdown("### 🔗 Import Existing Dataset")
                import_source = st.radio(
                    "Source",
                    ["📁 Upload file", "🌐 File URL", "🤗 Hugging Face dataset", "🗄️ Database URL"],
                    key="db_import_source",
                    horizontal=True,
                )

                if import_source.endswith("Upload file"):
                    st.caption(
                        "Upload a CSV, TSV, JSON, JSONL, Excel, or Parquet file. "
                        "Columns and types are inferred from the contents."
                    )
                    uploaded = st.file_uploader(
                        "Dataset file",
                        type=[e.lstrip(".") for e in _TABULAR_EXTS],
                        key="import_file_uploader",
                    )
                    with st.form("import_file_form", clear_on_submit=False):
                        default_name = _sanitize_table_name(uploaded.name.rsplit(".", 1)[0]) if uploaded else ""
                        up_table_name = st.text_input(
                            "Table name", value=default_name, key="import_file_table_name",
                            placeholder="my_dataset",
                        )
                        up_max_rows = st.number_input(
                            "Max rows to import", min_value=10, max_value=50000, value=5000, step=500,
                            key="import_file_max_rows",
                        )
                        submitted_file = st.form_submit_button("Import File", type="primary", width="stretch")
                        if submitted_file:
                            if uploaded is None:
                                st.error("Please choose a file to upload.")
                            else:
                                fmt = _detect_format(uploaded.name)
                                with st.spinner(f"Reading {uploaded.name}…"):
                                    rows, read_err = _read_tabular(uploaded.getvalue(), fmt)
                                if read_err:
                                    st.error(f"Could not read the file: {read_err}")
                                elif not rows:
                                    st.warning("The file contained no rows.")
                                else:
                                    rows = rows[: int(up_max_rows)]
                                    table_name = _sanitize_table_name(up_table_name or default_name or uploaded.name)
                                    _import_rows(
                                        table_name, _infer_columns(rows), rows,
                                        f"Imported from uploaded file {uploaded.name}",
                                        f"Table '{table_name}' was imported from the uploaded file {uploaded.name}.",
                                    )

                elif import_source.endswith("File URL"):
                    with st.form("import_url_form", clear_on_submit=False):
                        st.caption(
                            "Paste a direct link to a data file — a GitHub raw URL, a public bucket object, "
                            "or a Google Sheets CSV export link."
                        )
                        file_url = st.text_input(
                            "File URL", key="import_file_url",
                            placeholder="https://raw.githubusercontent.com/user/repo/main/data.csv",
                        )
                        fmt_choice = st.selectbox(
                            "Format", ["auto"] + [e.lstrip(".") for e in _TABULAR_EXTS],
                            key="import_url_format",
                        )
                        url_table_name = st.text_input(
                            "Table name (blank = derive from the file name)", key="import_url_table_name"
                        )
                        url_max_rows = st.number_input(
                            "Max rows to import", min_value=10, max_value=50000, value=5000, step=500,
                            key="import_url_max_rows",
                        )
                        submitted_url = st.form_submit_button("Fetch & Import", type="primary", width="stretch")
                        if submitted_url:
                            url = file_url.strip()
                            if not url:
                                st.error("Please provide a file URL.")
                            elif not url.lower().startswith(("http://", "https://")):
                                st.error("Only http:// and https:// URLs are supported.")
                            else:
                                fmt = fmt_choice if fmt_choice != "auto" else _detect_format(url)
                                if not fmt:
                                    st.error(
                                        "Could not tell the file format from the URL. "
                                        "Pick one explicitly in the Format dropdown."
                                    )
                                else:
                                    raw, dl_err = None, None
                                    try:
                                        with st.spinner("Downloading…"):
                                            resp, blocked = safe_get(url, timeout=120)
                                            if blocked:
                                                dl_err = blocked
                                            elif resp.status_code != 200:
                                                dl_err = f"the server returned {resp.status_code}."
                                            else:
                                                chunks, total = [], 0
                                                for chunk in resp.iter_content(chunk_size=1 << 20):
                                                    chunks.append(chunk)
                                                    total += len(chunk)
                                                    if total > _MAX_DOWNLOAD_BYTES:
                                                        dl_err = "the file is larger than the 200 MB limit."
                                                        break
                                                raw = b"".join(chunks) if dl_err is None else None
                                    except Exception as e:
                                        dl_err = str(e)[:300]

                                    if dl_err:
                                        st.error(f"Download failed: {dl_err}")
                                    else:
                                        with st.spinner("Parsing…"):
                                            rows, read_err = _read_tabular(raw, fmt)
                                        if read_err:
                                            st.error(f"Could not read the file: {read_err}")
                                        elif not rows:
                                            st.warning("The file contained no rows.")
                                        else:
                                            rows = rows[: int(url_max_rows)]
                                            derived = url.split("?")[0].rstrip("/").split("/")[-1].rsplit(".", 1)[0]
                                            table_name = _sanitize_table_name(url_table_name or derived)
                                            _import_rows(
                                                table_name, _infer_columns(rows), rows,
                                                f"Imported from {url}",
                                                f"Table '{table_name}' was imported from {url}.",
                                            )

                elif import_source.endswith("Database URL"):
                    with st.form("import_database_form", clear_on_submit=False):
                        st.caption(
                            "Provide a database connection URL to introspect its schema, e.g. "
                            "`postgresql://user:pass@host:5432/dbname` or `sqlite:///path/to/file.db`."
                        )
                        db_url = st.text_input("Database URL", key="import_db_url_input", type="password")
                        submitted_import = st.form_submit_button("Import Schema", type="primary", width="stretch")
                        if submitted_import:
                            if not db_url.strip():
                                st.error("Please provide a database URL.")
                            else:
                                imported_tables, import_err = _introspect_database_url(db_url)
                                if import_err:
                                    st.error(f"Failed to import: {import_err}")
                                elif not imported_tables:
                                    st.warning("Connected successfully, but no tables were found.")
                                else:
                                    req = st.session_state.get("requirements_for_review")
                                    if not isinstance(req, dict) or "error" in req:
                                        req = {"project_name": "Imported Database"}
                                    req["database_schema"] = {
                                        "tables": imported_tables,
                                        "assumptions": ["Imported from an existing database via connection URL."],
                                    }
                                    st.session_state.requirements_for_review = req
                                    try:
                                        save_artifact(st.session_state.session_id, "requirements", req)
                                    except Exception:
                                        pass
                                    st.success(f"✅ Imported {len(imported_tables)} table(s) from the database.")
                                    st.session_state["db_show_import_form"] = False
                                    st.rerun()
                else:
                    with st.form("import_hf_form", clear_on_submit=False):
                        st.caption(
                            "Enter a Hugging Face dataset ID — the same value you'd pass to "
                            "`load_dataset(...)`, e.g. `Buraaq/quran-md-ayahs`. "
                            "The dataset's schema and rows are imported into a new table."
                        )
                        hf_id = st.text_input(
                            "Dataset ID", key="import_hf_id_input", placeholder="Buraaq/quran-md-ayahs"
                        )
                        hf_split_choice = st.text_input(
                            "Split (leave blank for the first available)", key="import_hf_split_input",
                            placeholder="train",
                        )
                        hf_max_rows = st.number_input(
                            "Max rows to import", min_value=10, max_value=5000, value=500, step=100,
                            key="import_hf_max_rows",
                            help="Large datasets are paged in via the Hugging Face datasets-server API; "
                                 "keep this modest to avoid a long import.",
                        )
                        submitted_hf = st.form_submit_button("Import Dataset", type="primary", width="stretch")
                        if submitted_hf:
                            if not hf_id.strip():
                                st.error("Please provide a dataset ID.")
                            else:
                                with st.spinner(f"Looking up `{hf_id.strip()}` on Hugging Face…"):
                                    splits, split_err = _hf_list_splits(hf_id)
                                if split_err:
                                    st.error(f"Failed to load dataset: {split_err}")
                                else:
                                    wanted = hf_split_choice.strip()
                                    match = next(
                                        (cs for cs in splits if not wanted or cs[1] == wanted), None
                                    )
                                    if match is None:
                                        available = ", ".join(sorted({s for _, s in splits}))
                                        st.error(f"Split '{wanted}' not found. Available splits: {available}")
                                    else:
                                        config, split = match
                                        bar = st.progress(0.0, text="Downloading rows…")
                                        columns, rows, fetch_err = _hf_fetch(
                                            hf_id, config, split, int(hf_max_rows),
                                            progress=lambda p: bar.progress(p, text="Downloading rows…"),
                                        )
                                        bar.empty()

                                        if fetch_err:
                                            st.error(f"Failed to load dataset: {fetch_err}")
                                        elif not rows:
                                            st.warning("The dataset returned no rows.")
                                        else:
                                            table_name = _sanitize_table_name(hf_id)
                                            _import_rows(
                                                table_name, columns, rows,
                                                f"Imported from Hugging Face dataset {hf_id.strip()} ({split})",
                                                f"Table '{table_name}' was imported from the Hugging Face dataset "
                                                f"{hf_id.strip()} (split: {split}).",
                                            )

            st.divider()

            # ----------------------------------------------------------------
            # Browse the live database — every table that actually exists,
            # including ones absent from the requirements schema.
            # ----------------------------------------------------------------
            st.markdown("## 🗃️ Browse Database")

            if not DB_AVAILABLE:
                st.info("Database helper not available. Please check db/db_service.py is accessible.")
            else:
                def _mask_db_url(url: str) -> str:
                    """Hide any password in a connection URL before displaying it."""
                    if "@" not in url or "://" not in url:
                        return url
                    scheme, rest = url.split("://", 1)
                    creds, host = rest.rsplit("@", 1)
                    user = creds.split(":", 1)[0]
                    return f"{scheme}://{user}:••••@{host}"

                all_tables = list_domain_tables()
                db_url_display = _mask_db_url(get_database_url() or "")
                if db_url_display:
                    st.caption(f"Connected to `{db_url_display}`")

                # The database is shared across sessions, so it also holds tables from
                # unrelated past projects. This project's tables are the ones registered
                # to this session plus any table named in the current schema.
                existing = {t.lower(): t for t in all_tables}
                project_names = list(list_project_tables(st.session_state.session_id))
                _req_browse = st.session_state.get("requirements_for_review")
                if isinstance(_req_browse, dict) and "error" not in _req_browse:
                    project_names += [
                        t.get("name", "")
                        for t in ((_req_browse.get("database_schema") or {}).get("tables") or [])
                        if isinstance(t, dict) and t.get("name")
                    ]

                seen = set()
                project_tables = []
                for name in project_names:
                    real = existing.get(str(name).lower())
                    if real and real not in seen:
                        seen.add(real)
                        project_tables.append(real)

                other_count = len(all_tables) - len(project_tables)
                show_all = st.checkbox(
                    f"Show all tables in the database ({other_count} unrelated to this project)",
                    key="db_browse_show_all",
                    help="The database file is shared across sessions, so it also contains "
                         "tables left over from earlier projects.",
                    disabled=other_count <= 0,
                )
                live_tables = all_tables if show_all else project_tables

                if other_count > 0:
                    _stale = [t for t in all_tables if t not in set(project_tables)]
                    with st.expander(f"🗑️ Delete tables from earlier sessions ({len(_stale)})"):
                        st.caption("Permanently drops these tables and their rows. This project's tables are kept.")
                        _sure = st.checkbox("I understand this cannot be undone", key="db_drop_confirm")
                        if st.button("Delete tables from earlier sessions", disabled=not _sure, key="db_drop_stale"):
                            st.session_state["db_dropped"] = drop_domain_tables(_stale)
                            st.rerun()
                if st.session_state.get("db_dropped"):
                    st.success(f"Deleted {st.session_state.pop('db_dropped')} table(s) from earlier sessions.")

                if not live_tables:
                    if project_tables or not all_tables:
                        st.info(
                            "No tables for this project yet. Use **Create Dataset** or "
                            "**Import Existing Dataset** above to add one."
                        )
                    else:
                        st.info(
                            f"No tables belong to this project yet. The database holds "
                            f"{other_count} table(s) from earlier sessions — tick the box "
                            "above to view them."
                        )
                else:
                    overview = []
                    for tname in live_tables:
                        n = count_rows(tname)
                        overview.append({
                            "Table": tname,
                            "Columns": len(get_table_columns(tname)),
                            "Rows": n if n >= 0 else "—",
                        })

                    c1, c2 = st.columns(2)
                    with c1:
                        st.metric("Tables shown", len(live_tables))
                    with c2:
                        st.metric(
                            "Total rows",
                            sum(r["Rows"] for r in overview if isinstance(r["Rows"], int)),
                        )

                    if PANDAS_AVAILABLE:
                        st.dataframe(pd.DataFrame(overview), width="stretch", hide_index=True)
                    else:
                        for r in overview:
                            st.write(f"• **{r['Table']}** — {r['Columns']} cols, {r['Rows']} rows")

                    st.markdown("### 🔍 Inspect a table")
                    picked = st.selectbox("Table", live_tables, key="db_browse_table")
                    if picked:
                        browse_limit = st.slider(
                            "Rows to show", 10, 500, 50, step=10, key="db_browse_limit"
                        )
                        picked_rows = fetch_objects(picked, limit=int(browse_limit))
                        if not picked_rows:
                            st.info(f"Table `{picked}` is empty.")
                        elif PANDAS_AVAILABLE:
                            df_browse = pd.DataFrame(picked_rows)
                            for field in ("password", "pwd", "secret", "token", "key", "api_key", "access_token"):
                                if field in df_browse.columns:
                                    df_browse[field] = df_browse[field].astype(str).apply(lambda _: "••••••")
                            st.dataframe(df_browse, width="stretch", hide_index=True)
                            st.download_button(
                                f"📥 Download {picked} as CSV",
                                data=df_browse.to_csv(index=False),
                                file_name=f"{picked}.csv",
                                mime="text/csv",
                                width="stretch",
                                key=f"db_browse_dl_{picked}",
                            )
                        else:
                            st.json(picked_rows[:20])

            st.divider()

            # Show actual database rows (objects) from requirements
            req = st.session_state.get("requirements_for_review")
            if req and isinstance(req, dict) and "error" not in req:
                db = req.get("database_schema", {}) or {}
                schema_tables = db.get("tables", []) if isinstance(db.get("tables"), list) else []
                
                if schema_tables and DB_AVAILABLE:
                    st.markdown("## 📦 Objects (Table Rows)")
                    
                    # Get table names from requirements schema
                    table_names = [t.get("name", "") for t in schema_tables if t.get("name")]
                    
                    if table_names:
                        # Display each table from requirements
                        for table_info in schema_tables:
                            table_name = table_info.get("name", "")
                            if not table_name:
                                continue
                            
                            # Auto-create table if it doesn't exist
                            if not table_exists(table_name):
                                columns = table_info.get("columns", [])
                                if columns:
                                    with st.spinner(f"Creating table `{table_name}` from schema..."):
                                        created, error_msg = create_table_from_schema(table_name, columns)
                                        _tried = st.session_state.setdefault("_db_autocreate_tried", set())
                                        if created and table_name not in _tried:
                                            # Rerun at most once per table: if the table still isn't
                                            # visible afterwards, rerunning forever would block every tab after this one.
                                            _tried.add(table_name)
                                            st.success(f"✅ Table `{table_name}` created successfully!")
                                            st.rerun()
                                        elif created:
                                            continue
                                        else:
                                            st.error(f"❌ Could not create table `{table_name}`")
                                            st.code(f"Error: {error_msg}", language="text")
                                            # Show schema for debugging
                                            with st.expander(f"🔍 Debug: Schema for {table_name}"):
                                                st.json({"name": table_name, "columns": columns})
                                            continue
                                else:
                                    st.warning(f"⚠️ Table `{table_name}` has no column definitions. Skipping.")
                                    continue
                            
                            # Check if table exists in database (after creation attempt)
                            tables_in_db = list_domain_tables()
                            if table_name.lower() in [t.lower() for t in tables_in_db]:
                                st.markdown(f"### 📊 {table_name}")
                                
                                limit = st.slider(
                                    f"Rows to show ({table_name}):",
                                    10, 200, 50,
                                    key=f"db_row_limit_{table_name}"
                                )
                                
                                rows = fetch_objects(table_name, limit=limit)
                                if rows:
                                    if PANDAS_AVAILABLE:
                                        df = pd.DataFrame(rows)
                                        
                                        # Mask sensitive fields
                                        sensitive_fields = ["password", "pwd", "secret", "token", "key", "api_key", "access_token"]
                                        for field in sensitive_fields:
                                            if field in df.columns:
                                                df[field] = df[field].astype(str).apply(lambda _: "••••••")
                                        
                                        st.dataframe(df, width="stretch", hide_index=True)
                                        
                                        # Download CSV
                                        csv = df.to_csv(index=False)
                                        st.download_button(
                                            f"📥 Download {table_name} as CSV",
                                            data=csv,
                                            file_name=f"{table_name}_data.csv",
                                            mime="text/csv",
                                            width="stretch",
                                            key=f"download_{table_name}"
                                        )
                                    else:
                                        # Fallback: show as JSON
                                        st.json(rows[:20])
                                else:
                                    st.info(f"Table `{table_name}` exists but is empty.")
                                
                                # Form to add new row (generic for any table)
                                st.markdown(f"### ➕ Add row to {table_name}")
                                table_columns = get_table_columns(table_name)
                                # Remove 'id' if it's auto-increment
                                editable_columns = [col for col in table_columns if col.lower() != "id"]
                                
                                if editable_columns:
                                    with st.form(f"add_row_{table_name}", clear_on_submit=True):
                                        form_data = {}
                                        for col in editable_columns:
                                            # Use password input for password fields
                                            if "password" in col.lower() or "pwd" in col.lower():
                                                form_data[col] = st.text_input(col, type="password", key=f"input_{table_name}_{col}")
                                            else:
                                                form_data[col] = st.text_input(col, key=f"input_{table_name}_{col}")
                                        
                                        submitted = st.form_submit_button(f"Insert Row into {table_name}", width="stretch")
                                        if submitted:
                                            # Check if all required fields are filled
                                            if all(form_data.values()):
                                                try:
                                                    insert_object(table_name, form_data)
                                                    st.success(f"Row inserted into {table_name} ✅")
                                                    st.rerun()
                                                except Exception as e:
                                                    st.error(f"Error inserting row: {str(e)}")
                                            else:
                                                st.error("Please fill all fields.")
                                
                                st.divider()
                            else:
                                # Table doesn't exist in database yet
                                st.info(f"Table `{table_name}` is defined in schema but doesn't exist in database yet.")
                    else:
                        st.info("No tables found in requirements schema.")
                elif schema_tables:
                    st.info("Database helper not available. Please check db.py is accessible.")
            
            st.markdown("## 🗄️ Database Schema")

            req = st.session_state.get("requirements_for_review")
            if not req or not isinstance(req, dict) or "error" in req:
                st.info("Generate requirements first (Chat → Turn into structured Requirements).")
            else:
                db = req.get("database_schema", {}) or {}
                tables = db.get("tables", []) if isinstance(db.get("tables"), list) else []

                # Quick summary
                c1, c2 = st.columns(2)
                with c1:
                    st.metric("Tables", len(tables))
                with c2:
                    st.metric("Assumptions", len(db.get("assumptions", []) or []))

                if db.get("assumptions"):
                    with st.expander("📝 Assumptions", expanded=False):
                        for a in db["assumptions"]:
                            st.write(f"• {a}")

                if not tables:
                    st.warning("No tables were generated. Try regenerating requirements with more details.")
                else:
                    st.divider()
                    
                    # Unified table view: All columns from all tables in one table
                    if PANDAS_AVAILABLE:
                        all_columns_rows = []
                        all_relationships_rows = []
                        
                        for t in tables:
                            table_name = t.get("name", "table")
                            cols = t.get("columns", []) if isinstance(t.get("columns"), list) else []
                            rels = t.get("relationships", []) if isinstance(t.get("relationships"), list) else []
                            
                            # Collect all columns
                            for c in cols:
                                all_columns_rows.append({
                                    "Table": table_name,
                                    "Column": c.get("name", ""),
                                    "Type": c.get("type", ""),
                                    "PK": "✅" if c.get("pk") else "",
                                    "Nullable": "✅" if c.get("nullable") else "",
                                    "Unique": "✅" if c.get("unique") else "",
                                    "Default": c.get("default", "") or "—",
                                    "Notes": c.get("notes", "") or "—",
                                })
                            
                            # Collect all relationships
                            for r in rels:
                                all_relationships_rows.append({
                                    "From Table": table_name,
                                    "To Table": r.get("to_table", ""),
                                    "Type": r.get("type", ""),
                                    "FK": r.get("fk", "") or "—",
                                    "References": r.get("ref", "") or "—",
                                    "Notes": r.get("notes", "") or "—",
                                })
                        
                        # Show unified columns table
                        if all_columns_rows:
                            st.markdown("### 📊 All Columns (Unified View)")
                            df_columns = pd.DataFrame(all_columns_rows)
                            # Force column order
                            column_order = ["Table", "Column", "Type", "PK", "Nullable", "Unique", "Default", "Notes"]
                            df_columns = df_columns[[col for col in column_order if col in df_columns.columns]]
                            st.dataframe(df_columns, width="stretch", hide_index=True)
                            
                            # Download button for CSV
                            csv = df_columns.to_csv(index=False)
                            st.download_button(
                                "📥 Download Columns as CSV",
                                data=csv,
                                file_name="database_columns.csv",
                                mime="text/csv",
                                width="stretch"
                            )
                            st.divider()
                        
                        # Show unified relationships table
                        if all_relationships_rows:
                            st.markdown("### 🔗 All Relationships (Unified View)")
                            df_relationships = pd.DataFrame(all_relationships_rows)
                            # Force column order
                            rel_order = ["From Table", "To Table", "Type", "FK", "References", "Notes"]
                            df_relationships = df_relationships[[col for col in rel_order if col in df_relationships.columns]]
                            st.dataframe(df_relationships, width="stretch", hide_index=True)
                            
                            # Download button for CSV
                            csv = df_relationships.to_csv(index=False)
                            st.download_button(
                                "📥 Download Relationships as CSV",
                                data=csv,
                                file_name="database_relationships.csv",
                                mime="text/csv",
                                width="stretch"
                            )
                            st.divider()
                        
                        # Show sample data rows if available
                        all_sample_rows = []
                        for t in tables:
                            table_name = t.get("name", "table")
                            # Check for sample_rows, sample_data, or data fields
                            sample_data = (
                                t.get("sample_rows") or 
                                t.get("sample_data") or 
                                t.get("data") or 
                                t.get("rows") or
                                []
                            )
                            
                            if isinstance(sample_data, list) and len(sample_data) > 0:
                                for row in sample_data:
                                    if isinstance(row, dict):
                                        row_with_table = {"Table": table_name}
                                        row_with_table.update(row)
                                        all_sample_rows.append(row_with_table)
                        
                        # Display sample data if available
                        if all_sample_rows:
                            st.markdown("### 📋 Sample Data (Table Records)")
                            df_sample = pd.DataFrame(all_sample_rows)
                            
                            # Mask sensitive fields (password, pwd, secret, token, key, etc.)
                            sensitive_fields = ["password", "pwd", "secret", "token", "key", "api_key", "access_token"]
                            for field in sensitive_fields:
                                if field in df_sample.columns:
                                    df_sample[field] = df_sample[field].astype(str).apply(lambda _: "••••••")
                            
                            # Reorder: Table first, then other columns
                            if "Table" in df_sample.columns:
                                other_cols = [col for col in df_sample.columns if col != "Table"]
                                df_sample = df_sample[["Table"] + other_cols]
                            
                            st.dataframe(df_sample, width="stretch", hide_index=True)
                            
                            # Download button for CSV
                            csv = df_sample.to_csv(index=False)
                            st.download_button(
                                "📥 Download Sample Data as CSV",
                                data=csv,
                                file_name="database_sample_data.csv",
                                mime="text/csv",
                                width="stretch"
                            )
                            st.divider()
                        
                        # Try to query actual database tables if they exist
                        try:
                            from db import db_session
                            from sqlalchemy import text, inspect
                            
                            # Get list of actual tables from database
                            with db_session() as s:
                                inspector = inspect(s.bind)
                                actual_tables = inspector.get_table_names()
                            
                            # Filter to only tables that match our schema
                            schema_table_names = {t.get("name", "").lower() for t in tables if t.get("name")}
                            matching_tables = [t for t in actual_tables if t.lower() in schema_table_names]
                            
                            if matching_tables:
                                st.markdown("### 💾 Actual Database Records")
                                st.info(f"Found {len(matching_tables)} matching table(s) in database. Showing sample records...")
                                
                                selected_table = st.selectbox(
                                    "Select table to view:",
                                    options=matching_tables,
                                    key="db_table_selector"
                                )
                                
                                if selected_table:
                                    limit = st.slider("Rows to show:", 10, 100, 50, key="db_row_limit")
                                    
                                    try:
                                        with db_session() as s:
                                            # Use parameterized query for safety
                                            result = s.execute(
                                                text(f'SELECT * FROM "{selected_table}" LIMIT :limit'),
                                                {"limit": limit}
                                            )
                                            rows = [dict(row._mapping) for row in result]
                                        
                                        if rows:
                                            df_actual = pd.DataFrame(rows)
                                            
                                            # Mask sensitive fields
                                            for field in sensitive_fields:
                                                if field in df_actual.columns:
                                                    df_actual[field] = df_actual[field].astype(str).apply(lambda _: "••••••")
                                            
                                            st.dataframe(df_actual, width="stretch", hide_index=True)
                                            
                                            # Download button
                                            csv = df_actual.to_csv(index=False)
                                            st.download_button(
                                                f"📥 Download {selected_table} as CSV",
                                                data=csv,
                                                file_name=f"{selected_table}_data.csv",
                                                mime="text/csv",
                                                width="stretch"
                                            )
                                        else:
                                            st.info(f"Table '{selected_table}' is empty.")
                                    except Exception as e:
                                        st.warning(f"Could not query table '{selected_table}': {str(e)}")
                        except (ImportError, Exception):
                            # SQLAlchemy or database not available, skip actual table querying
                            pass
                    
                    # Detailed view: Each table in its own expander
                    st.markdown("### 📋 Detailed Table View")
                    for t in tables:
                        name = t.get("name", "table")
                        purpose = t.get("purpose", "—")
                        cols = t.get("columns", []) if isinstance(t.get("columns"), list) else []
                        rels = t.get("relationships", []) if isinstance(t.get("relationships"), list) else []
                        idxs = t.get("indexes", []) if isinstance(t.get("indexes"), list) else []

                        with st.expander(f"🧩 {i18n.label_table(name)} — {purpose}", expanded=False):
                            # Columns table
                            if cols:
                                if PANDAS_AVAILABLE:
                                    rows = []
                                    for c in cols:
                                        rows.append({
                                            "Column": c.get("name", ""),
                                            "Type": c.get("type", ""),
                                            "PK": "✅" if c.get("pk") else "",
                                            "Nullable": "✅" if c.get("nullable") else "",
                                            "Unique": "✅" if c.get("unique") else "",
                                            "Default": c.get("default", "") or "—",
                                            "Notes": c.get("notes", "") or "—",
                                        })
                                    df = pd.DataFrame(rows)
                                    # Force column order
                                    col_order = ["Column", "Type", "PK", "Nullable", "Unique", "Default", "Notes"]
                                    df = df[[col for col in col_order if col in df.columns]]
                                    st.dataframe(df, width="stretch", hide_index=True)
                                else:
                                    # Fallback if pandas not available
                                    rows = []
                                    for c in cols:
                                        rows.append({
                                            "Column": c.get("name", ""),
                                            "Type": c.get("type", ""),
                                            "PK": "✅" if c.get("pk") else "",
                                            "Nullable": "✅" if c.get("nullable") else "",
                                            "Unique": "✅" if c.get("unique") else "",
                                            "Default": c.get("default", "") or "—",
                                            "Notes": c.get("notes", "") or "—",
                                        })
                                    st.dataframe(rows, width="stretch", hide_index=True)
                            else:
                                st.info("No columns defined.")

                            # Sample data rows for this table
                            sample_data = (
                                t.get("sample_rows") or 
                                t.get("sample_data") or 
                                t.get("data") or 
                                t.get("rows") or
                                []
                            )
                            
                            if isinstance(sample_data, list) and len(sample_data) > 0:
                                st.markdown("**📋 Sample Data**")
                                if PANDAS_AVAILABLE:
                                    df_sample = pd.DataFrame(sample_data)
                                    
                                    # Mask sensitive fields
                                    sensitive_fields = ["password", "pwd", "secret", "token", "key", "api_key", "access_token"]
                                    for field in sensitive_fields:
                                        if field in df_sample.columns:
                                            df_sample[field] = df_sample[field].astype(str).apply(lambda _: "••••••")
                                    
                                    st.dataframe(df_sample, width="stretch", hide_index=True)
                                else:
                                    # Fallback: show as JSON
                                    st.json(sample_data[:10])  # Limit to 10 rows

                            # Indexes
                            if idxs:
                                st.markdown("**📑 Indexes**")
                                for ix in idxs:
                                    st.write(f"• `{ix}`")

                            # Relationships as table
                            if rels:
                                st.markdown("**🔗 Relationships**")
                                if PANDAS_AVAILABLE:
                                    rel_rows = []
                                    for r in rels:
                                        rel_rows.append({
                                            "To Table": r.get("to_table", ""),
                                            "Type": r.get("type", ""),
                                            "FK": r.get("fk", "") or "—",
                                            "References": r.get("ref", "") or "—",
                                            "Notes": r.get("notes", "") or "—",
                                        })
                                    df_rel = pd.DataFrame(rel_rows)
                                    if not df_rel.empty:
                                        st.dataframe(df_rel, width="stretch", hide_index=True)
                                else:
                                    # Fallback: show as list
                                    for r in rels:
                                        rel_type = r.get("type", "")
                                        to_table = r.get("to_table", "")
                                        fk = r.get("fk", "")
                                        ref = r.get("ref", "")
                                        notes = r.get("notes", "")
                                        
                                        st.write(
                                            f"• `{name}` → `{to_table}` "
                                            f"({rel_type})"
                                        )
                                        if fk and ref:
                                            st.caption(f"  FK: `{fk}` → `{ref}`")
                                        if notes:
                                            st.caption(f"  {notes}")

                # Provide SQL export
                st.divider()
                if tables:
                    col_json, col_pg, col_sqlite = st.columns(3)
                    with col_json:
                        st.download_button(
                            "📥 Download Schema JSON",
                            data=json.dumps(db, indent=2),
                            file_name="database_schema.json",
                            mime="application/json",
                            use_container_width=True,
                        )
                    with col_pg:
                        try:
                            from agents.database_agent import DatabaseAgent as _DBA
                            _dba = _DBA.__new__(_DBA)
                            pg_ddl = _dba.generate_ddl(db, dialect="postgresql")
                        except Exception:
                            pg_ddl = "-- DDL generation failed"
                        st.download_button(
                            "📥 Download PostgreSQL DDL",
                            data=pg_ddl,
                            file_name="schema_postgresql.sql",
                            mime="text/plain",
                            use_container_width=True,
                        )
                    with col_sqlite:
                        try:
                            from agents.database_agent import DatabaseAgent as _DBA
                            _dba = _DBA.__new__(_DBA)
                            sqlite_ddl = _dba.generate_ddl(db, dialect="sqlite")
                        except Exception:
                            sqlite_ddl = "-- DDL generation failed"
                        st.download_button(
                            "📥 Download SQLite DDL",
                            data=sqlite_ddl,
                            file_name="schema_sqlite.sql",
                            mime="text/plain",
                            use_container_width=True,
                        )

        # TAB 5: PLANNING
        with tab_planning:
            st.session_state.active_tab = 4
            st.markdown("## 📅 Planning Manager Agent")
            st.info(
                "Creates an executable MVP (Minimum Viable Product) plan (tasks, risks) "
                "from your requirements and design. Generate requirements and design first."
            )
            req = st.session_state.get("requirements_for_review")
            design = st.session_state.get("interface_design")

            if req and isinstance(req, dict) and "error" not in req:
                project_name = req.get("project_name", "Project")
                features = req.get("features", [])
                st.markdown("### Inputs")
                st.write(f"**{project_name}** — {len(features)} feature(s) | Design: {'✅' if design and isinstance(design, dict) else '—'}")

                if st.button("📅 Generate plan", type="primary", key="gen_planning"):
                    if analyzer and analyzer.api_key:
                        planning_agent = PlanningManagerAgent(analyzer.api_key)
                        with st.spinner("Generating plan…"):
                            plan = planning_agent.generate_cycle_plan(req, design)
                        if isinstance(plan, dict) and "error" not in plan:
                            st.session_state.cycle_plan = plan
                            try:
                                # "cycle_plan", not "plan": this is the
                                # same artifact the pipeline saves at
                                # the other call site, and the one name
                                # `_RESUMABLE` and the portfolio read.
                                save_artifact(st.session_state.session_id,
                                              "cycle_plan", plan)
                            except Exception:
                                pass
                            st.rerun()
                        else:
                            st.error(plan.get("error", "Failed to generate plan."))
                            if plan.get("solution"):
                                st.info(plan["solution"])
                    else:
                        st.error("Anthropic API key not found.")

                plan = st.session_state.get("cycle_plan")
                if plan and isinstance(plan, dict) and "error" not in plan:
                    st.divider()
                    st.markdown("### Development plan")
                    st.write(f"**{plan.get('plan_name', 'Plan')}**")
                    if not (plan.get("tasks") or plan.get("risks")):
                        st.warning("Agent returned minimal content. Try generating again or add more detail to requirements.")
                    if plan.get("tasks"):
                        if PANDAS_AVAILABLE:
                            task_rows = []
                            for t in plan["tasks"]:
                                task_rows.append({
                                    "ID": t.get("id", ""),
                                    "Title": t.get("title", ""),
                                    "Agent": t.get("assigned_agent", ""),
                                    "Priority": t.get("priority", ""),
                                    "Features": ", ".join(t.get("feature_ids") or []) or "—",
                                    "Points": t.get("estimate") if t.get("estimate") is not None else "—",
                                    "Depends on": ", ".join(t.get("depends_on") or []) or "—",
                                })
                            st.dataframe(pd.DataFrame(task_rows), width="stretch", hide_index=True)
                        else:
                            for t in plan["tasks"]:
                                st.write(f"• **{t.get('id', '')}** {t.get('title', '')} — {t.get('priority', '')}")
                    if plan.get("risks"):
                        st.markdown("**Risks**")
                        for r in plan["risks"]:
                            st.write(f"• ⚠️ {r}")
                    with st.expander("View full JSON"):
                        st.json(plan)

                    st.download_button(
                        "📥 Download Plan JSON",
                        data=json.dumps(plan, indent=2),
                        file_name="plan.json",
                        mime="application/json",
                        width="stretch",
                    )
            else:
                st.info("Generate and confirm requirements first (Chat → Review) to enable planning.")

        # TAB 6: QUALITY
        with tab_quality:
            st.session_state.active_tab = 5
            st.markdown("## ✅ Quality Manager Agent")
            st.info(
                "Traceability & coverage of every requirement, plus an agent review of requirements, design, "
                "and database schema with a checklist, issues, and required fixes."
            )
            req = st.session_state.get("requirements_for_review")
            design = st.session_state.get("interface_design")
            db_schema = (req or {}).get("database_schema") if req and isinstance(req, dict) else None

            if req and isinstance(req, dict) and "error" not in req:
                st.markdown("### Inputs")
                st.write(f"Requirements ✅ | Design: {'✅' if design and isinstance(design, dict) else '—'} | DB schema: {'✅' if db_schema else '—'}")

                if st.button("✅ Generate quality report", type="primary", key="gen_quality"):
                    if analyzer and analyzer.api_key:
                        quality_agent = QualityManagerAgent(analyzer.api_key)
                        with st.spinner("Generating quality report…"):
                            report = quality_agent.generate_quality_report(
                                req, design, db_schema,
                                st.session_state.get("cycle_plan"))
                        if isinstance(report, dict) and "error" not in report:
                            st.session_state.quality_report = report
                            try:
                                save_artifact(st.session_state.session_id, "quality_report", report)
                            except Exception:
                                pass
                            st.rerun()
                        else:
                            st.error(report.get("error", "Failed to generate report."))
                            if report.get("solution"):
                                st.info(report["solution"])
                    else:
                        st.error("Anthropic API key not found.")

                st.divider()
                st.markdown("## 🔗 Traceability & Coverage")
                st.info(
                    "Links every requirement to the screens, tables, tasks and acceptance criteria that cover it, "
                    "shows what a change would affect, and validates the generated code. No API calls needed."
                )
                plan = st.session_state.get("cycle_plan")
                matrix = build_trace_matrix(req, design, plan)
                st.markdown("### Requirements coverage")
                c1, c2, c3 = st.columns(3)
                c1.metric("Coverage score", f"{int(matrix['coverage'] * 100)}%")
                c2.metric("Features", len(matrix["features"]))
                c3.metric("Features with gaps", sum(1 for r in matrix["features"] if r["gaps"]))
                st.caption("Checked against: " + ", ".join(matrix["available"]) + ". Generate more artifacts to widen the check.")

                if matrix["features"] and PANDAS_AVAILABLE:
                    st.dataframe(pd.DataFrame([{
                        "Feature": f"{r['id']} {r['name']}",
                        "Screens": ", ".join(r["screens"]) or "—",
                        "Tables": ", ".join(r["tables"]) or "—",
                        "Tasks": ", ".join(r["tasks"]) or "—",
                        "Criteria": r["acceptance_criteria"],
                        "Coverage": f"{int(r['coverage'] * 100)}%",
                        "Gaps": ", ".join(r["gaps"]) or "—",
                    } for r in matrix["features"]]), width="stretch", hide_index=True)
                else:
                    for r in matrix["features"]:
                        st.write(f"• **{r['id']} {r['name']}** — {int(r['coverage'] * 100)}%, gaps: {', '.join(r['gaps']) or 'none'}")

                orphans = {k: v for k, v in matrix["orphans"].items() if v}
                if orphans:
                    st.markdown("**Not linked to any requirement**")
                    for kind, items in orphans.items():
                        st.write(f"• {kind}: {', '.join(items)}")

                st.divider()
                st.markdown("### Change impact")
                baseline = st.session_state.get("trace_baseline")
                if baseline:
                    diff = diff_requirements(baseline, req)
                    changed = diff["added"] + diff["modified"] + diff["removed"]
                    if changed:
                        base_matrix = build_trace_matrix(baseline, design, plan)
                        st.warning(f"Since the last pipeline run — added: {diff['added'] or '—'}, "
                                   f"modified: {diff['modified'] or '—'}, removed: {diff['removed'] or '—'}")
                        impact = change_impact(base_matrix, changed)
                        st.write(f"Affected screens: {', '.join(impact['screens']) or '—'}")
                        st.write(f"Affected tables: {', '.join(impact['tables']) or '—'}")
                        st.write(f"Affected tasks: {', '.join(impact['tasks']) or '—'}")
                        st.write(f"Re-run: **{' → '.join(impact['steps_to_rerun'])}**")
                    else:
                        st.success("Requirements match the last pipeline run — nothing to re-run.")
                    if st.button("Mark current requirements as baseline", key="trace_set_baseline"):
                        st.session_state.trace_baseline = copy.deepcopy(req)
                        st.rerun()
                else:
                    st.caption("Run the pipeline (or set a baseline) to track edits.")
                    if st.button("Set baseline now", key="trace_set_baseline0"):
                        st.session_state.trace_baseline = copy.deepcopy(req)
                        st.rerun()

                picked = st.multiselect(
                    "What if I change…",
                    [str(r["id"]) for r in matrix["features"]],
                    format_func=lambda i: next((f"{r['id']} {r['name']}" for r in matrix["features"] if str(r["id"]) == i), i),
                    key="trace_whatif",
                )
                if picked:
                    impact = change_impact(matrix, picked)
                    st.write(f"Screens: {', '.join(impact['screens']) or '—'} | Tables: {', '.join(impact['tables']) or '—'} | "
                             f"Tasks: {', '.join(impact['tasks']) or '—'}")
                    st.write(f"Re-run: **{' → '.join(impact['steps_to_rerun'])}**")

                st.divider()
                st.markdown("### Test cases")
                _cases = generate_test_cases(req)
                if _cases:
                    st.caption(f"{len(_cases)} case(s) generated from acceptance criteria; the export includes runnable stubs.")
                    if PANDAS_AVAILABLE:
                        st.dataframe(pd.DataFrame([{
                            "ID": c["id"], "Feature": c["feature"], "Given": c["given"] or "—",
                            "When": c["when"] or "—", "Then": c["then"],
                        } for c in _cases]), width="stretch", hide_index=True)
                    st.download_button("📥 Download test cases JSON", data=json.dumps(_cases, indent=2),
                                       file_name="test_cases.json", mime="application/json",
                                       width="stretch", key="dl_test_cases")
                else:
                    st.info("No acceptance criteria in the requirements yet.")

                st.divider()
                st.markdown("### Validate generated code")
                st.caption("Runs the schema checks, executes the SQLite DDL, and syntax-checks the backend (needs Node). "
                           "On failure, the owning agent is asked to fix it using the error messages.")
                db_schema = req.get("database_schema")
                has_db = isinstance(db_schema, dict) and bool(db_schema.get("tables"))
                design_ok = isinstance(design, dict) and "error" not in design
                if not (has_db or design_ok):
                    st.info("Generate a database schema or design first.")
                elif st.button("🔧 Validate & self-heal", type="primary", key="trace_heal"):
                    api_key = analyzer.api_key if analyzer and analyzer.api_key else None

                    def _scaffold(r, d):
                        sch = r.get("database_schema")
                        return build_scaffold_files(r, d if design_ok else None, sch if isinstance(sch, dict) and sch.get("tables") else None)

                    def _fix_db(r, messages):
                        if not api_key:
                            return {"error": "No API key"}
                        return DatabaseAgent(api_key)._fix_schema(r["database_schema"], messages, r)

                    with st.spinner("Validating…"):
                        result = self_heal(req, design, _scaffold, {"database": _fix_db})
                    if result["rounds"]:
                        st.session_state.requirements_for_review = result["requirements"]
                    st.session_state.trace_heal_result = result

                result = st.session_state.get("trace_heal_result")
                if result:
                    if not result["problems"]:
                        st.success("✅ All checks pass." if not result["rounds"] else
                                   f"✅ Fixed after {len(result['rounds'])} round(s).")
                    else:
                        st.error(f"{len(result['problems'])} problem(s) remain")
                        for p in result["problems"]:
                            st.write(f"• [{p['step']}] {p['check']}: {p['message']}")
                    for rd in result["rounds"]:
                        st.caption(f"Round {rd['round']}: {len(rd['problems'])} problem(s), "
                                   f"asked: {', '.join(rd['healed_steps']) or 'nobody (no fixer available)'}")

                st.download_button(
                    "📥 Download Traceability JSON",
                    data=json.dumps(matrix, indent=2),
                    file_name="traceability.json",
                    mime="application/json",
                    width="stretch",
                )

                report = st.session_state.get("quality_report")
                if report and isinstance(report, dict) and "error" not in report:
                    st.divider()
                    st.markdown("### Quality assessment report")
                    if not report.get("checklist") and not report.get("issues") and not report.get("recommendations"):
                        st.warning("Agent returned minimal content. Try generating again.")
                    _last_fix = st.session_state.get("fix_gaps_summary")
                    if _last_fix:
                        st.caption(f"Last fix run: {_last_fix['checks_before']} → {_last_fix['checks_after']} failing checks "
                                   f"({', '.join(('✓ ' if x['ok'] else '✗ ') + x['step'] for x in _last_fix['steps']) or 'nothing to fix'})")

                    def _short(text: Any, limit: int = 150) -> str:
                        first = str(text or "").strip().split(". ")[0].rstrip(".")
                        return first if len(first) <= limit else first[: limit - 1].rstrip() + "…"

                    _issues = [i for i in (report.get("issues") or []) if isinstance(i, dict)]
                    _sev = {k: sum(1 for i in _issues if i.get("severity") == k) for k in ("High", "Medium", "Low")}
                    _checks = report.get("checklist") or {}
                    st.write(f"**{sum(1 for v in _checks.values() if v)}/{len(_checks)} checks passed** · "
                             f"{len(_issues)} issues ({_sev['High']} high, {_sev['Medium']} medium, {_sev['Low']} low)")
                    if _checks:
                        _labels = {
                            "requirements_complete": "Requirements complete",
                            "design_consistent": "Design consistent with requirements",
                            "db_matches_requirements": "Database matches requirements",
                            "nfr_defined": "Non-functional requirements defined",
                        }
                        _by_check = issues_by_check(report)
                        for k, v in _checks.items():
                            _name = _labels.get(k, k)
                            _why = _by_check.get(k, [])
                            if v or not _why:
                                st.write(f"{'✅' if v else '❌'} {_name}")
                                continue
                            with st.expander(f"❌ {_name} — {len(_why)} issue(s)"):
                                for iss in _why:
                                    st.write(f"**{str(iss.get('severity', '')).upper()}** · {_short(iss.get('message') or iss.get('item'))}")

                    _fixable = group_fixable(report)
                    if failing_checks(report) and _fixable:
                        st.caption("Sends High/Medium issues to the owning agent (requirements → database → design), then re-reviews. ~1–3 min.")
                        if st.button("🛠️ Fix these issues", type="primary", key="fix_gaps_btn"):
                            if not (analyzer and analyzer.api_key):
                                st.error("Anthropic API key not found.")
                            else:
                                _key = analyzer.api_key

                                def _fix_req(r, msgs):
                                    agent = RequirementsAnalystAgent()
                                    agent.api_key = _key
                                    agent.headers = {"x-api-key": _key, "anthropic-version": "2023-06-01", "Content-Type": "application/json"}
                                    return agent.revise_requirements(r, msgs)

                                def _fix_db(r, msgs):
                                    sch = r.get("database_schema")
                                    if not isinstance(sch, dict):
                                        return {"error": "No schema to fix"}
                                    return DatabaseAgent(_key)._fix_schema(sch, msgs, r)

                                def _fix_design(r, d, msgs):
                                    return DesignGenerationAgent(_key).generate_design(r, feedback=msgs)

                                def _recheck(r, d):
                                    return QualityManagerAgent(_key).generate_quality_report(
                                        r, d, r.get("database_schema"),
                                        st.session_state.get("cycle_plan"))

                                _before = len(failing_checks(report))
                                with st.status("Fixing issues…", expanded=True) as _status:
                                    _out = fix_gaps(
                                        req, design, report,
                                        {"requirements": _fix_req, "database": _fix_db, "design": _fix_design},
                                        _recheck,
                                        progress=lambda step: st.write(f"Running {step}…" if step != "quality" else "Re-running quality review…"),
                                    )
                                    _status.update(label="Done", state="complete")
                                st.session_state.requirements_for_review = _out["requirements"]
                                if _out["design"] is not None:
                                    st.session_state.interface_design = _out["design"]
                                _new = _out["report"]
                                if isinstance(_new, dict) and "error" not in _new:
                                    st.session_state.quality_report = _new
                                for _kind, _val in (("requirements", _out["requirements"]), ("design", _out["design"]), ("quality_report", _new)):
                                    try:
                                        if isinstance(_val, dict) and "error" not in _val:
                                            save_artifact(st.session_state.session_id, _kind, _val)
                                    except Exception:
                                        pass
                                st.session_state["fix_gaps_summary"] = {
                                    "steps": _out["steps"], "checks_before": _before,
                                    "checks_after": len(failing_checks(_new)) if isinstance(_new, dict) else _before,
                                }
                                st.rerun()

                    if report.get("required_fixes"):
                        with st.expander(f"Required fixes ({len(report['required_fixes'])})"):
                            for f in report["required_fixes"]:
                                st.write(f"• {_short(f, 220)}")

                    if report.get("recommendations"):
                        with st.expander(f"Recommendations ({len(report['recommendations'])})"):
                            for r in report["recommendations"]:
                                st.write(f"• {_short(r, 220)}")

                    with st.expander("View full JSON"):
                        st.json(report)

                    st.download_button(
                        "📥 Download Quality Report JSON",
                        data=json.dumps(report, indent=2),
                        file_name="quality_report.json",
                        mime="application/json",
                        width="stretch",
                    )
            else:
                st.info("Generate requirements first (Chat → Review) to enable quality checks.")

        # TAB 7: BUILD -- turn the specifications into code, two ways
        with tab_impl:
            st.markdown("## ⚙️ Build")
            st.caption(
                "Turn the approved specification into a runnable application. "
                "Two generators, the same inputs: the template derives code "
                "deterministically from the tables, screens and colours; the "
                "model writes it. Both are parsed afterwards, so this is the "
                "one place in the pipeline where quality is measured rather "
                "than judged."
            )

            _req = st.session_state.get("requirements_for_review")
            _des = st.session_state.get("interface_design")
            _sch = (_req or {}).get("database_schema") if isinstance(_req, dict) else None
            _req_ok = isinstance(_req, dict) and "error" not in _req
            _sch_ok = isinstance(_sch, dict) and bool(_sch.get("tables"))
            _des_ok = isinstance(_des, dict) and "error" not in _des

            if not _req_ok:
                st.info("Generate requirements first (Chat → Review) to enable the build.")
            else:
                cols = st.columns(3)
                cols[0].metric("Requirements", "ready")
                cols[1].metric("Schema", "ready" if _sch_ok else "missing")
                cols[2].metric("Design", "ready" if _des_ok else "missing")
                if not (_sch_ok or _des_ok):
                    st.warning(
                        "Add a database schema or a design first — the generators "
                        "derive the tables and screens from them."
                    )

                def _render_build(result, label):
                    """Show what was written, what was refused, what parsed."""
                    write, syntax = result.get("write"), result.get("syntax")
                    if not write:
                        st.error(
                            f"{label} produced nothing: "
                            f"{(result.get('artifact') or {}).get('error', 'unknown')}"
                        )
                        return
                    a, b, c = st.columns(3)
                    a.metric("Files written", len(write["written"]))
                    b.metric("Parsed clean", len(syntax["ok"]) if syntax else 0)
                    # A failure is the interesting number, so it gets a delta
                    # that reads as bad rather than sitting as a bare zero.
                    failed = len(syntax["failed"]) if syntax else 0
                    c.metric("Parse failures", failed,
                             delta=None if not failed else f"-{failed}",
                             delta_color="inverse")
                    if write["refused"]:
                        st.error(
                            "Refused unsafe paths: "
                            + ", ".join(f"`{r['path']}` ({r['why']})"
                                        for r in write["refused"])
                        )
                    if syntax and syntax["failed"]:
                        with st.expander("Parse failures", expanded=True):
                            for f in syntax["failed"]:
                                st.markdown(f"**{f['path']}**")
                                st.code(f["error"], language="text")
                    if syntax and syntax["skipped"]:
                        st.caption(
                            f"{len(syntax['skipped'])} file(s) had no checker "
                            "for their type — reported as unchecked, not as passing."
                        )
                    with st.expander(f"{len(write['written'])} files", expanded=False):
                        for p in write["written"]:
                            st.markdown(f"- `{p}`")

                left, right = st.columns(2)

                with left:
                    st.markdown("#### Template")
                    st.caption("Deterministic, no model call, no cost.")
                    if st.button("Generate from template", width="stretch",
                                 disabled=not (_sch_ok or _des_ok)):
                        import tempfile
                        from pathlib import Path as _P
                        from agents.implementation_agent import (
                            check_syntax as _chk, write_files as _wf)
                        from utils.code_scaffold import build_scaffold_files as _bsf
                        with st.spinner("Deriving the application…"):
                            try:
                                scaffold = _bsf(_req, _des if _des_ok else None,
                                                _sch if _sch_ok else None)
                                art = {"stack": "template-express-sqlite-vite",
                                       "files": [{"path": p, "content": c}
                                                 for p, c in scaffold.items()]}
                                target = _P(tempfile.mkdtemp()) / "app"
                                w = _wf(art, target)
                                st.session_state.build_template = {
                                    "artifact": art, "write": w,
                                    "syntax": _chk(_P(w["root"]), w["written"]),
                                }
                            except Exception as exc:  # noqa: BLE001
                                st.session_state.build_template = {
                                    "artifact": {"error": f"{type(exc).__name__}: {exc}"},
                                    "write": None, "syntax": None}
                    if st.session_state.get("build_template"):
                        _render_build(st.session_state.build_template, "Template")

                with right:
                    st.markdown("#### Model")
                    st.caption("One model call. Costs credit.")
                    # The key comes from the environment, as everywhere else in
                    # this file; `analyzer.api_key` is the same value and is
                    # what the pipeline call site uses.
                    _key = (getattr(st.session_state.get("analyzer"), "api_key", None)
                            or os.getenv("ANTHROPIC_API_KEY") or "")
                    if not _key:
                        st.caption("Set ANTHROPIC_API_KEY in .env to enable this.")
                    if st.button("Generate with the model", width="stretch",
                                 disabled=not (_sch_ok or _des_ok) or not _key):
                        import tempfile
                        from pathlib import Path as _P
                        from agents.implementation_agent import generate_and_write
                        with st.spinner("Writing the application…"):
                            target = _P(tempfile.mkdtemp()) / "app"
                            st.session_state.build_model = generate_and_write(
                                _key, _req, _sch or {},
                                _des if _des_ok else {}, target)
                    if st.session_state.get("build_model"):
                        _render_build(st.session_state.build_model, "Model")

                if st.session_state.get("build_template") and st.session_state.get("build_model"):
                    t = st.session_state.build_template.get("syntax") or {}
                    m = st.session_state.build_model.get("syntax") or {}
                    st.markdown("#### Side by side")
                    st.caption(
                        "Parsing is a floor, not a quality score: it says the code "
                        "is syntactically valid, not that it implements the "
                        "requirements. Running it and passing the acceptance tests "
                        "is the stronger claim, and neither generator is checked "
                        "that far yet."
                    )
                    st.table({
                        "": ["files", "parsed clean", "parse failures", "unchecked"],
                        "Template": [len((st.session_state.build_template.get("write") or {}).get("written", [])),
                                     len(t.get("ok", [])), len(t.get("failed", [])),
                                     len(t.get("skipped", []))],
                        "Model": [len((st.session_state.build_model.get("write") or {}).get("written", [])),
                                  len(m.get("ok", [])), len(m.get("failed", [])),
                                  len(m.get("skipped", []))],
                    })

                # ----------------------------------------------------------
                # Deploy
                # ----------------------------------------------------------
                # The objective names deployment as an organizational
                # function, and it was the only named one with nothing behind
                # it: the build wrote an application and stopped, so the work
                # ended at "here are some files" and never reached "here is
                # how this runs on a machine that is not yours".
                _built = (st.session_state.get("build_template")
                          or st.session_state.get("build_model"))
                _built_root = ((_built or {}).get("write") or {}).get("root")
                if _built_root:
                    st.markdown("---")
                    st.markdown("#### Deploy")
                    st.caption(
                        "Derived from the application on disk, not from the "
                        "requirements: what is packaged is what was actually "
                        "built. Deterministic — no model call, no cost — "
                        "because deploying a known stack is a template "
                        "problem, and a model that invents a port or a base "
                        "image produces something that looks deployable and "
                        "is not."
                    )
                    if st.button("Generate deployment files", width="stretch",
                                 key="gen_deploy"):
                        from pathlib import Path as _P
                        from agents.deployment_agent import generate_and_write as _dep
                        with st.spinner("Packaging the application…"):
                            _art, _rep = _dep(_P(_built_root))
                            st.session_state.deployment = {"artifact": _art,
                                                           "write": _rep}
                    _dep_state = st.session_state.get("deployment")
                    if _dep_state:
                        _art = _dep_state.get("artifact") or {}
                        if _art.get("error"):
                            st.error(_art["error"])
                        else:
                            _rep = _dep_state.get("write") or {}
                            d1, d2, d3 = st.columns(3)
                            d1.metric("Target", _art.get("target", "—"))
                            d2.metric("Services", len(_art.get("services", [])))
                            d3.metric("Files written", len(_rep.get("written", [])))
                            # A note that begins DATA LOSS is the one thing in
                            # this panel that must not be left to an expander.
                            for _n in _art.get("notes", []):
                                (st.error if str(_n).startswith("DATA LOSS")
                                 else st.info)(_n)
                            if _art.get("urls"):
                                st.markdown("**Once it is up**")
                                for _label, _url in _art["urls"].items():
                                    st.markdown(f"- {_label}: `{_url}`")
                            st.markdown("**Run it**")
                            st.code("\n".join(_art.get("run_instructions", [])),
                                    language="bash")
                            if _rep.get("skipped"):
                                st.warning("Refused: "
                                           + ", ".join(str(x) for x in _rep["skipped"]))
                            with st.expander(
                                    f"{len(_rep.get('written', []))} deployment files",
                                    expanded=False):
                                for _f in _art.get("files", []):
                                    st.markdown(
                                        f"- `{_f.get('path')}` — "
                                        f"{_f.get('purpose', '')}")

        # TAB 8: SUPPORT
        with tab_support:
            st.session_state.active_tab = 6
            st.markdown("## 🎧 Support Manager Agent")
            with st.expander("📖 App documentation", expanded=False):
                st.markdown("""
**LLM Requirements Analyzer** helps you turn natural language into structured requirements, design, and project governance using AI agents (TSPi-style).

**Tabs and workflow**
- **Chat** — Describe your project in plain language; the Requirements Agent turns it into structured requirements.
- **Review** — Inspect and edit requirements, then lock them for downstream use.
- **Design** — Generate interface/screen design from requirements; edit and lock the design.
- **Database** — Derive or edit database schema from requirements.
- **Planning** — Create cycle/sprint plans and briefs from requirements and design.
- **Quality** — Run the Quality Manager Agent to gate-check requirements, design, and DB consistency; view checklist, issues, and recommendations.
- **Support** — Generate a support governance package (baselines, app documentation, glossary) and read this documentation.

**How to use**
1. Set your **Anthropic API key** (`ANTHROPIC_API_KEY` in `.env`).
2. In **Chat**, describe the app; use **Review** to finalize requirements.
3. Optionally run **Design**, **Database**, and **Planning**; then **Quality** to validate.
4. In **Support**, generate the governance package when requirements (and optionally design/DB/plan) are ready.
                """)
            st.info(
                "Produces support governance artifacts: documentation of your app, "
                "baseline artifacts, and glossary."
            )
            req = st.session_state.get("requirements_for_review")
            design = st.session_state.get("interface_design")
            db_schema = (req or {}).get("database_schema") if req and isinstance(req, dict) else None
            cycle_plan = st.session_state.get("cycle_plan")

            if req and isinstance(req, dict) and "error" not in req:
                st.markdown("### Inputs")
                st.write(f"Requirements ✅ | Design: {'✅' if design else '—'} | DB: {'✅' if db_schema else '—'} | MVP plan: {'✅' if cycle_plan else '—'}")

                if st.button("🎧 Generate support package", type="primary", key="gen_support"):
                    if analyzer and analyzer.api_key:
                        support_agent = SupportManagerAgent(analyzer.api_key)
                        with st.spinner("Generating support governance package…"):
                            pkg = support_agent.generate_support_package(req, design, db_schema, cycle_plan)
                        if isinstance(pkg, dict) and "error" not in pkg:
                            st.session_state.support_governance = pkg
                            try:
                                save_artifact(st.session_state.session_id, "support_governance", pkg)
                            except Exception:
                                pass
                            st.rerun()
                        else:
                            st.error(pkg.get("error", "Failed to generate package."))
                            if pkg.get("solution"):
                                st.info(pkg["solution"])
                    else:
                        st.error("Anthropic API key not found.")

                pkg = st.session_state.get("support_governance")
                if pkg and isinstance(pkg, dict) and "error" not in pkg:
                    st.divider()
                    st.markdown("### Support governance package")
                    if not (pkg.get("app_documentation") or pkg.get("baseline_artifacts") or pkg.get("glossary")):
                        st.warning("Agent returned minimal content. Try generating again or ensure requirements/design are complete.")

                    if pkg.get("app_documentation"):
                        st.markdown("**Documentation (your app)**")
                        st.markdown(pkg.get("app_documentation", ""))

                    if pkg.get("baseline_artifacts"):
                        st.markdown("**Baseline artifacts**")
                        for a in pkg["baseline_artifacts"]:
                            st.write(f"• {a}")

                    if pkg.get("glossary") and isinstance(pkg["glossary"], dict):
                        st.markdown("**Glossary**")
                        for term, defn in pkg["glossary"].items():
                            st.write(f"• **{term}**: {defn}")

                    with st.expander("View full JSON"):
                        st.json(pkg)

                    st.download_button(
                        "📥 Download Support Package JSON",
                        data=json.dumps(pkg, indent=2),
                        file_name="support_package.json",
                        mime="application/json",
                        width="stretch",
                    )
            else:
                st.info("Generate requirements first (Chat → Review) to enable support package generation.")


        # ----------------------------
        # TAB 9: CLIENTS AND PROJECTS
        # ----------------------------
        # Resuming made a session reachable, but a session is not a customer.
        # An organization that takes commercial work has to know who asked for
        # it and which piece of work it belongs to; until now the store knew
        # only a session id, so there was a history with no owner. This tab is
        # that record: customers hold projects, projects hold sessions, and a
        # session already holds artifacts.
        with tab_clients:
            st.session_state.active_tab = 8
            st.markdown("### 🏢 Clients and projects")
            st.caption(
                "A project's current state is the newest artifact of each kind "
                "across every session attached to it -- not one session's "
                "output, since work usually spans several."
            )

            _customers = list_customers()

            col_new_c, col_new_p = st.columns(2)
            with col_new_c:
                with st.form("new_customer", clear_on_submit=True):
                    st.markdown("**New customer**")
                    _cname = st.text_input("Name", key="cust_name")
                    _ccontact = st.text_input("Contact", key="cust_contact")
                    if st.form_submit_button("Add customer", width="stretch"):
                        if add_customer(_cname, _ccontact):
                            st.success(f"Added {_cname}.")
                            st.rerun()
                        else:
                            st.warning("A customer needs a name.")

            with col_new_p:
                with st.form("new_project", clear_on_submit=True):
                    st.markdown("**New project**")
                    if _customers:
                        _owner = st.selectbox(
                            "Customer",
                            options=[c["id"] for c in _customers],
                            format_func=lambda cid: next(
                                c["name"] for c in _customers if c["id"] == cid),
                            key="proj_owner",
                        )
                        _pname = st.text_input("Project name", key="proj_name")
                        _pstatus = st.selectbox(
                            "Status", options=list(PROJECT_STATUSES),
                            key="proj_status")
                        if st.form_submit_button("Add project", width="stretch"):
                            if add_project(_owner, _pname, _pstatus):
                                st.success(f"Added {_pname}.")
                                st.rerun()
                            else:
                                st.warning("A project needs a customer and a name.")
                    else:
                        st.caption("Add a customer first.")
                        st.form_submit_button("Add project", disabled=True)

            _projects = list_projects()
            if not _projects:
                st.info(
                    "No projects yet. Add a customer and a project, then attach "
                    "this working session to it so the work has an owner."
                )
            else:
                st.markdown("---")
                st.markdown("#### Portfolio")
                for _p in _projects:
                    _head = (f"{_p['customer_name'] or 'unknown customer'} — "
                             f"{_p['name']}  ·  {_p['status']}  ·  "
                             f"{_p['session_count']} session"
                             f"{'s' if _p['session_count'] != 1 else ''}")
                    with st.expander(_head, expanded=False):
                        _c1, _c2 = st.columns([2, 3])
                        with _c1:
                            _new_status = st.selectbox(
                                "Status", options=list(PROJECT_STATUSES),
                                index=list(PROJECT_STATUSES).index(_p["status"])
                                if _p["status"] in PROJECT_STATUSES else 0,
                                key=f"status_{_p['id']}",
                            )
                            if _new_status != _p["status"]:
                                if st.button("Save status",
                                             key=f"savestatus_{_p['id']}"):
                                    if set_project_status(_p["id"], _new_status):
                                        st.rerun()
                        with _c2:
                            _this = st.session_state.get("session_id", "")
                            _attached = project_sessions(_p["id"])
                            if _this and _this in _attached:
                                st.caption(
                                    f"This session ({_this}) is attached to "
                                    f"this project.")
                            elif _this:
                                if st.button(
                                        "Attach this working session",
                                        key=f"attach_{_p['id']}",
                                        width="stretch"):
                                    if link_session_to_project(_p["id"], _this):
                                        st.success("Attached.")
                                        st.rerun()
                                    else:
                                        st.warning("Could not attach.")

                        if _attached:
                            st.markdown("**Sessions**")
                            for _sid in _attached:
                                st.write(f"• `{_sid}`")

                        _latest = project_latest_artifacts(_p["id"])
                        if _latest:
                            st.markdown("**Latest work across the project**")
                            st.write(", ".join(sorted(_latest)))
                            # Loading a project loads the newest of each kind,
                            # which may come from several sessions at once --
                            # something resuming a single session cannot do.
                            if st.button("Load this project's work into the app",
                                         key=f"load_{_p['id']}",
                                         width="stretch"):
                                _landed = []
                                for _kind, _state_key in _RESUMABLE.items():
                                    _payload = _latest.get(_kind)
                                    if (isinstance(_payload, dict) and _payload
                                            and "error" not in _payload):
                                        st.session_state[_state_key] = _payload
                                        _landed.append(_kind)
                                if "requirements" in _landed:
                                    st.session_state.requirements_confirmed = True
                                if _landed:
                                    st.session_state.resumed_from = (
                                        f"project {_p['name']}")
                                    st.success("Loaded " + ", ".join(sorted(_landed)))
                                    st.rerun()
                                else:
                                    st.warning(
                                        "This project holds no artifact this app "
                                        "can load.")
                            with st.expander("View JSON"):
                                st.json(_latest)
                        else:
                            st.caption(
                                "No artifacts yet. Attach a session that has "
                                "produced some.")

        # TAB 8: TRACEABILITY


if __name__ == "__main__":
    main()