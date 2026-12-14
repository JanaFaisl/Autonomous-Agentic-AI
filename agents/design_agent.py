import errno
import json
import time
from typing import Dict, Any, List, Optional

import requests
import streamlit as st

from core.language import with_language
from core.prompts import with_review_feedback
from core.design_catalog import (catalog_block, expand as expand_catalog,
                                 unknown_components)
from core.design_checks import defect_notes
from core.traceability import uncovered_features
from core.constants import (
    DEFAULT_MODEL, model_for, MAX_RETRIES, MAX_ITERATIONS, DESIGN_MAX_EXECUTION_TIME, DESIGN_MAX_TOKENS,
    direct_call_kwargs, DESIGN_CALL_TIMEOUT_S,
    EXPONENTIAL_BACKOFF_BASE, ERROR_NO_API_KEY, SOLUTION_ADD_API_KEY,
    MSG_CONNECTION_ISSUE, MSG_RETRYING,
)
from core.models import PYDANTIC_AVAILABLE, DesignOutputModel
from core.direct_mode import extract as _tool_reply, payload_extras
from core.llm import CREWAI_AVAILABLE, Agent, Task, Crew, Process, get_llm
from core.utils import parse_json_from_text, extract_crewai_output, message_text, create_error_response
from utils.io_suppression import suppress_stderr, suppress_io


def _snip_crew_error(message: str, limit: int = 2800) -> str:
    """CrewAI often prefixes exceptions with the full task description; keep the tail for debugging."""
    message = (message or "").strip()
    if len(message) <= limit:
        return message
    return "…(truncated)\n" + message[-limit:]


def _retryable_transport_error(exc: BaseException) -> bool:
    """True for likely network/transport failures — avoid matching 'connection' inside requirement text."""
    et = type(exc).__name__
    if et in (
        "ConnectionError",
        "TimeoutError",
        "ConnectTimeout",
        "ReadTimeout",
        "SSLError",
        "APIConnectionError",
        "NameResolutionError",
        "gaierror",
    ):
        return True
    if isinstance(exc, OSError):
        err = getattr(exc, "errno", None)
        if err in (
            errno.ECONNREFUSED,
            errno.ETIMEDOUT,
            errno.ENETUNREACH,
            errno.EHOSTUNREACH,
            errno.ECONNRESET,
        ):
            return True
    try:
        import httpx

        if isinstance(exc, (httpx.ConnectError, httpx.TimeoutException, httpx.ReadTimeout)):
            return True
    except Exception:
        pass
    try:
        if isinstance(
            exc,
            (
                requests.exceptions.ConnectionError,
                requests.exceptions.Timeout,
                requests.exceptions.ConnectTimeout,
            ),
        ):
            return True
    except Exception:
        pass
    tail = str(exc).lower()[-2000:]
    return any(
        needle in tail
        for needle in (
            "connection refused",
            "connection reset",
            "temporary failure in name resolution",
            "name or service not known",
            "getaddrinfo failed",
            "sslerror",
            "tlsv",
            "timed out",
            "timeout expired",
            "read timed out",
            "connect timed out",
            "could not resolve host",
            "network is unreachable",
        )
    )


class DesignGenerationAgent:
    """Agent responsible for generating UI/UX design specifications using CrewAI."""

    @classmethod
    def _build_task_prompt(cls, requirements_summary: str) -> str:
        """Build the full task description, with the project's part last.

        The order is load-bearing, so do not tidy the requirements back into
        the middle. Everything above them is identical for every call of every
        project, which is what lets a provider serve it from its prompt cache;
        the requirements used to sit in the middle, leaving only about 450 of
        1,756 tokens ahead of the first thing that varies.

        It was costing money. Across the four stored CREWAI runs the arm wrote
        486,755 tokens into the cache and read 43,792 back -- a ratio of 0.09,
        and a cache write is charged at a premium over plain input, so caching
        as it stood cost more than not caching at all.

        Two things to know about that measurement. Nothing in this repository
        asks for caching: `cache_control` appears nowhere, so the writes are
        CrewAI's own doing, which is why the direct arms show no cache traffic
        at all. And that asymmetry stays, deliberately. NOCREW is defined as
        the same prompts sequenced by ordinary Python, caching is transport
        rather than prompt, and hand-optimising one arm's transport would be a
        larger intervention than letting each arm behave as its framework
        does. It belongs in the write-up as a measured property of the
        framework, not as something to even out here.

        Trimmed at the same time: COMPONENT EXPECTATIONS, which described what
        a Header, Button, Input, Card and List are now that the catalog names
        them as entries, and the second icon list, which disagreed with the
        first -- twelve icons in ICONOGRAPHY RULES against seven in the output
        format. The aesthetic sections stay; a catalog does not replace them.
        """
        catalog = catalog_block()
        return with_language(f"""You are a Senior Product Designer and UX Architect working at a high-quality software company.

Your responsibility is to design a **real, production-ready user interface** based on structured software requirements.
The output must resemble a **modern iOS / Android application** that users can realistically tap, navigate, and interact with — not a wireframe, concept sketch, or decorative mockup.

You are designing for:
• usability
• clarity
• realistic user behavior
• interactive live preview

━━━━━━━━━━━━━━━━━━━━━━
DESIGN MINDSET (MANDATORY)
━━━━━━━━━━━━━━━━━━━━━━
Think like a real product team shipping a usable app:

• Every screen must have a clear purpose
• Every component must justify its existence
• Primary actions must be visually dominant
• Secondary actions must be discoverable but subtle
• Layouts must feel intentional, spaced, and balanced
• UI must feel clickable and touch-friendly

Avoid:
✗ decorative filler
✗ vague components
✗ empty screens
✗ generic labels
✗ wireframe-style layouts

━━━━━━━━━━━━━━━━━━━━━━
VISUAL & UX PRINCIPLES
━━━━━━━━━━━━━━━━━━━━━━
• Use strong visual hierarchy (Primary → Secondary → Supporting)
• Prefer cards, sections, lists, and containers over flat layouts
• Use rounded corners, soft shadows, and subtle borders
• Buttons must look tappable
• Inputs must look editable
• Cards must suggest navigation when appropriate
• Use whitespace intentionally — never clutter
• Gradients are allowed ONLY for headers or primary actions (subtle only)

━━━━━━━━━━━━━━━━━━━━━━
INTERACTION & NAVIGATION
━━━━━━━━━━━━━━━━━━━━━━
Design the UI assuming it will be **fully interactive**:

• Navigation patterns must feel native (top bar, bottom nav, back)
• Every screen must be reachable: some other screen's interaction, or the
  navigation, must lead to it. A screen nothing opens is reported as an error.
• Buttons should clearly imply navigation or actions
• Cards may navigate to detail screens
• Use realistic user flows (Home → Details → Action → Result)

━━━━━━━━━━━━━━━━━━━━━━
ICONOGRAPHY RULES (STRICT)
━━━━━━━━━━━━━━━━━━━━━━
• DO NOT use emojis
• Use short, consistent icon names ONLY
• Allowed icons:
  home, search, user, settings, bell, bookmark,
  heart, filter, plus, edit, trash, share
• Icons must match interaction purpose
• Be consistent across screens

━━━━━━━━━━━━━━━━━━━━━━
OUTPUT FORMAT (STRICT)
━━━━━━━━━━━━━━━━━━━━━━
Return ONLY valid JSON using EXACTLY this structure:

{{
  "design_overview": "Brief professional summary of the design approach",
  "color_scheme": {{
    "primary": "#hex", "secondary": "#hex", "accent": "#hex",
    "surface": "#hex", "background": "#hex", "text_primary": "#hex",
    "error": "#hex", "success": "#hex", "warning": "#hex"
  }},
  "typography": {{
    "font_family": "...", "heading_font": "...", "body_font": "...",
    "sizes": {{...}}, "weights": {{...}}
  }},
  "navigation": {{"type": "top/bottom/side", "items": ["Home", "Search", "Profile"]}},
  "screens": [
    {{
      "name": "...", "purpose": "...",
      "feature_ids": ["F1"],
      "key_components": [
        {{
          "ref": "<exactly one COMPONENT CATALOG name>",
          "name": "What this one is called on this screen",
          "styling": "Visual description, max 25 words; quote any visible text in single quotes", "interaction": "What happens when tapped, max 15 words; name the screen it opens if any",
          "icon": "one name from ICONOGRAPHY RULES above, or none"
        }}
      ],
      "user_flow": "How users reach and leave this screen"
    }}
  ],
  "ui_components": [...],
  "responsive_design": "...",
  "accessibility": "...",
  "animations": "...",
  "icons": "..."
}}

━━━━━━━━━━━━━━━━━━━━━━
COMPONENT CATALOG
━━━━━━━━━━━━━━━━━━━━━━
Every component on every screen must set "ref" to one name from this list, and
to nothing else. The catalog fixes each entry's type, position, size and
imagery, so DO NOT write "type", "position", "size", "has_image" or
"image_type" -- they are filled in for you. Write only "ref", "name",
"styling", "interaction" and "icon".

{catalog}

• "name" is this component's own label, so one entry covers many uses: ref
  "Entity Card" with name "Doctor Card", or ref "Text Input" with name "Email
  Input". Use "Entity Card" and "Entity List" for whatever object this app is
  about.
• Position, size or imagery that genuinely differs from the entry for ONE use
  may be stated and will be kept. Otherwise leave them out.
• If no entry fits what you had in mind, pick the closest entry and describe
  the difference in "styling". NEVER invent a ref: an affordance with no entry
  behind it is reported as an error and the design is sent back.

━━━━━━━━━━━━━━━━━━━━━━
QUALITY BAR
━━━━━━━━━━━━━━━━━━━━━━
• FEATURE COVERAGE IS MANDATORY: every feature in the requirements (all of F1, F2, ...) must be fully designed on at least one screen, with the components needed to perform it (inputs, actions, lists, states). Set each screen's "feature_ids" to the requirement ids it implements; every requirement id must appear in at least one screen. Do not drop or merge away a feature to save space.
• Include as many screens as the features need (typically 5–10), each with 6–12 meaningful components; add a Profile/Settings screen only if the requirements call for accounts
• BE CONCISE: every string short (descriptions under 25 words); the whole JSON must stay well under 20,000 tokens or it will be cut off and rejected
• "ui_components": list ONLY the catalog refs this design actually uses, as {{"ref": "...", "name": "...", "styling": "how it looks in this app, max 15 words"}}. Do not restate the catalog.
• Screens must feel connected and realistic
• UI must look suitable for startup demos, usability testing, and live clickable preview

━━━━━━━━━━━━━━━━━━━━━━
STRUCTURED REQUIREMENTS TO DESIGN FROM
━━━━━━━━━━━━━━━━━━━━━━
{requirements_summary}

FINAL RULES: Output ONLY JSON. Start with {{ and end with }}. No markdown, no explanations.""")

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key
        # Initialize attributes to None first
        self.agent = None
        self.crew = None
        self.task = None
        self.api_base = "https://api.anthropic.com/v1"
        self.headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        } if self.api_key else {}

        # Role framing is built above the CrewAI guard so the direct path can
        # send the same text in the API's `system` field (condition NOCREW). One
        # source for both paths, so they cannot drift apart.
        self.role_spec = {
            "role": "UI/UX Design Specialist",
            "goal": "OUTPUT a complete JSON object with UI/UX design specifications including components, icons, images, and realistic app previews. You must produce the actual JSON output, not just think about it.",
            "backstory": """You are a senior product designer and UI/UX architect with extensive experience 
            creating production-ready, polished mobile applications. You think like a real product team, 
            prioritizing clarity, usability, and visual hierarchy. You excel at translating requirements 
            into detailed design specifications that resemble real iOS/Android apps, not wireframes. 
            Your designs are intentional, well-structured, and suitable for interactive prototypes. 
            You always produce complete, valid JSON outputs without unnecessary explanations.""",
        }

        if not CREWAI_AVAILABLE:
            return
    
        llm = get_llm("design")

        # Create CrewAI agent (uses get_llm() from ui.main_ui, typically Anthropic)
        agent_kwargs = {
            **self.role_spec,
            "verbose": False,
            "allow_delegation": False,
            "max_iter": MAX_ITERATIONS,
            # Design prompts are large; allow more time than the global default.
            "max_execution_time": DESIGN_MAX_EXECUTION_TIME,
        }
        if llm:
            agent_kwargs["llm"] = llm
        
        try:
            from utils.io_suppression import suppress_stderr
            with suppress_stderr():
                self.agent = Agent(**agent_kwargs)
        except Exception as e:
            # Only show error if it's not a telemetry-related error
            error_msg = str(e)
            if "signal" not in error_msg.lower() and "telemetry" not in error_msg.lower():
                st.error(f"Failed to create CrewAI DesignGenerationAgent: {e}")
            self.agent = None
            self.crew = None
            return
        
        # Create task — requirements are injected per call in generate_design()
        task_description = self._build_task_prompt("(requirements will be provided at generation time)")
        
        task_kwargs = {
            "description": task_description,
            "agent": self.agent,
            "expected_output": "A complete, valid JSON object starting with { and ending with }, containing design_overview, color_scheme, typography, navigation, screens (4-6 screens with 6-10 components each), ui_components, responsive_design, accessibility, animations, and icons. No markdown, no explanations, just pure JSON.",
        }
        
        # Add output_json if Pydantic is available
        if PYDANTIC_AVAILABLE and DesignOutputModel:
            task_kwargs["output_json"] = DesignOutputModel
        
        self.task = Task(**task_kwargs)
        
        # Create crew (suppress telemetry errors)
        try:
            from utils.io_suppression import suppress_stderr
            with suppress_stderr():
                self.crew = Crew(
                    agents=[self.agent],
                    tasks=[self.task],
                    verbose=False,
                    process=Process.sequential,
                )
        except Exception as e:
            error_msg = str(e)
            if "signal" not in error_msg.lower() and "telemetry" not in error_msg.lower():
                st.error(f"Failed to create CrewAI crew: {e}")
            self.crew = None

    def _direct_design_fallback(self, requirements_summary: str) -> dict:
        """Call Anthropic Messages API directly when CrewAI is unavailable or fails."""
        if not self.api_key:
            return {
                "error": "Anthropic API key not found",
                "solution": "Add ANTHROPIC_API_KEY to your .env file",
            }
        # The same task text the orchestrated path puts in Task.description, so
        # the two paths differ by the framework and not by their instructions.
        # This fallback used to send a hand-written compact prompt that capped
        # the design at "exactly 4 items" and never named the JSON field names,
        # written when the direct call ran at a quarter of the token budget. It
        # made every crew / no-crew contrast measure the prompt instead.
        prompt = self._build_task_prompt(requirements_summary) + (
            "\n\nOutput ONLY the JSON object. Start with { and end with }."
        )
        try:
            resp = requests.post(
                f"{self.api_base}/messages",
                headers=self.headers,
                json={
                    "model": model_for("design"),
                    **direct_call_kwargs("design"),
                    # NOCREW: role framing and/or a forced schema tool.
                    **payload_extras(self.role_spec, DesignOutputModel,
                                     "emit_design"),
                    "messages": [{"role": "user", "content": prompt}],
                },
                # Design's own budget, not the shared one: a 32000-token
                # generation runs ~400 s, past the shared cut-off. get_llm()
                # gives the orchestrated path the same number.
                timeout=DESIGN_CALL_TIMEOUT_S,
            )
            if resp.status_code == 200:
                data = resp.json()
                # NOCREW forces a tool call, so there is no text block to index.
                parsed = _tool_reply(data)
                if parsed is None:
                    # Not content[0]: thinking is on by default on the
                    # current models, so the first block is often a thinking
                    # block and this raised KeyError on the reply it was
                    # meant to parse.
                    parsed = parse_json_from_text(message_text(data))
                if isinstance(parsed, dict) and "error" not in parsed:
                    parsed["model_used"] = f'{model_for("design")} (direct)'
                    parsed["timestamp"] = time.strftime("%Y-%m-%d %H:%M:%S")
                    return parsed
                return {
                    "error": "Could not parse UI design JSON",
                    "solution": "Direct API returned non-JSON output. Please retry.",
                    # `resp.text`, not a `content` variable: this function
                    # never had one. Reaching this branch raised NameError
                    # instead of returning the error, so a design the model
                    # phrased unparseably was recorded by the harness as a
                    # crash in our own code -- and the raw reply this field
                    # exists to carry was lost with it.
                    "raw_response": (resp.text or "")[:4000],
                }
            if resp.status_code == 401:
                return {
                    "error": "Authentication failed",
                    "solution": "Check ANTHROPIC_API_KEY in your .env file",
                    "raw_error": resp.text,
                }
            return {
                "error": f"Anthropic API error {resp.status_code}",
                "solution": "Please retry shortly. If it persists, verify model name and account limits.",
                "raw_error": resp.text[:800],
            }
        except requests.exceptions.RequestException as e:
            return {
                "error": "Connection error. Unable to reach Anthropic API.",
                "solution": "Check network, VPN/firewall, and retry.",
                "raw_error": str(e),
            }

    def generate_design(self, requirements: Dict[str, Any], max_retries: int = MAX_RETRIES,
                        feedback: Optional[List[str]] = None,
                        current: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Generate the design. One pass, and no judgement of its content.

        ``current`` is the design this call is replacing, passed only on a
        repair pass. With it the agent is asked to edit that design; without
        it, to produce one again. The crew arm has asked for the edit since
        `cc4bd32` and this arm did not, which made the two arms' repair
        passes different operations -- see MEASURES.md section 8.

        This agent used to check its own output -- a feature no screen
        implements, a component whose `ref` is not in the catalog, a screen
        nothing navigates to, an affordance the schema cannot store -- and
        regenerate once with those notes, keeping the retry only if it had
        fewer faults. `_repair_notes` still computes them and the tests still
        cover it; nothing calls it on the way to an artifact any more.

        It was removed deliberately, and the reason is the experiment rather
        than the code. A quality-driven repair here reaches the direct arms
        only: the crew path never calls this method, it rebuilds the same
        prompt as a CrewAI Task. Mirroring it with a guardrail was the first
        answer and it was abandoned -- see agents/crew_pipeline.py -- because
        it put a repair on both sides of a comparison whose subject is
        whether the framework's own gate and cycle buy anything. With both
        sides single-pass, every loop in the study belongs to an arm that
        declares one: CREWAI's gate, or NOCREW_CYCLES'.

        What stays is `max_retries`, which retries a transport failure or a
        reply that will not parse. That is not a judgement of the design; it
        is not losing a paid call to a dropped connection.

        `expand_catalog` also stays. It fills a component's catalogued fields
        from its `ref` and rewrites nothing it does not recognise, and
        `crew_pipeline` applies it to crew output too, so it is a
        normalisation both arms share rather than a repair either one gets.
        """
        design = self._generate_design_once(requirements, max_retries,
                                            feedback, current)
        if not isinstance(design, dict) or "error" in design:
            return design
        expand_catalog(design)
        return design

    @staticmethod
    def _repair_notes(requirements: Dict[str, Any],
                      design: Dict[str, Any],
                      schema: Optional[Dict[str, Any]] = None) -> List[str]:
        """What is structurally wrong with this design, as instructions."""
        notes = [
            f"Feature {f.get('id')} '{f.get('name')}' is not designed on any screen: add a screen (or the needed "
            f"components on an existing one) that fully implements it and list '{f.get('id')}' in that screen's feature_ids."
            for f in uncovered_features(requirements, design)
        ]
        notes += [
            f"Component '{u['component']}' on screen '{u['screen']}' has ref "
            f"'{u['ref']}', which is not in the COMPONENT CATALOG. Replace it "
            f"with the closest catalog entry and put the difference in "
            f"'styling', or remove the component if nothing in the catalog "
            f"fits what it was for."
            for u in unknown_components(design)
        ]
        notes += defect_notes(design, schema)
        return notes

    def _generate_design_once(self, requirements: Dict[str, Any], max_retries: int = MAX_RETRIES,
                              feedback: Optional[List[str]] = None,
                              current: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Generate UI/UX design specification from requirements with retry logic.
        
        Args:
            requirements: Dictionary containing structured requirements.
            max_retries: Maximum number of retry attempts (default: MAX_RETRIES).
        
        Returns:
            Dictionary containing design specification or error information.
        """
        if not self.api_key:
            return create_error_response(ERROR_NO_API_KEY, SOLUTION_ADD_API_KEY)

        # One text for every repairable agent AND for the crew arm, which
        # builds it from the same two functions. See core/prompts.py.
        requirements_summary = with_review_feedback(
            json.dumps(requirements, indent=2), feedback, current, "design")

        # 1) Try CrewAI first — full orchestration with role, goal, and backstory context
        # If CrewAI unavailable, fall straight through to the direct API fallback below
        if not CREWAI_AVAILABLE or not self.crew or not self.task:
            return self._direct_design_fallback(requirements_summary)

        # Update task with requirements - force actual output
        self.task.description = self._build_task_prompt(requirements_summary)
        for attempt in range(max_retries):
            # Bind before any code that might throw (avoids UnboundLocalError on `result`).
            result = None
            try:
                from utils.io_suppression import suppress_io
                start_time = time.time()
                with suppress_io():
                    result = self.crew.kickoff(inputs={"requirements": requirements_summary})
                elapsed = time.time() - start_time
                if elapsed > 20:
                    st.caption(f"⏱️ Design generation completed in {elapsed:.1f}s")

                # ---- result processing (only reached when kickoff succeeded) ----
                if result is None:
                    if attempt < max_retries - 1:
                        continue
                    return {"error": "CrewAI agent returned no result.", "solution": "Please try again."}

                # Priority 1: Pydantic-validated dict
                if hasattr(result, "tasks_output") and result.tasks_output:
                    task_out = result.tasks_output[0]
                    if hasattr(task_out, "json_dict") and isinstance(task_out.json_dict, dict):
                        return task_out.json_dict
                    if hasattr(task_out, "json") and isinstance(task_out.json, dict):
                        return task_out.json

                # Priority 2: Extract and parse raw text
                content = extract_crewai_output(result)

                if not content:
                    return {
                        "error": "Empty response from CrewAI agent",
                        "solution": "The agent did not return any content. Please try again or check the agent configuration.",
                        "raw_response": str(result)[:800],
                    }

                parsed = parse_json_from_text(content)

                if "error" not in parsed:
                    return parsed

                error_details = {
                    "error": "Could not parse UI design JSON",
                    "parse_error": parsed.get("error", "Unknown error"),
                    "raw_response": parsed.get("raw_response", content[:1500]),
                    "extracted_content": content[:2000] if len(content) > 2000 else content,
                    "solution": "The agent returned content but it's not valid JSON. Please try again.",
                }
                if "json_error" in parsed:
                    error_details["json_error"] = parsed["json_error"]
                if "extracted_json" in parsed:
                    error_details["extracted_json"] = parsed["extracted_json"]
                return error_details
                    
            except Exception as e:
                error_msg = str(e)
                error_type = type(e).__name__
                snipped = _snip_crew_error(error_msg)
                transport = _retryable_transport_error(e)

                if attempt < max_retries - 1:
                    wait_time = (attempt + 1) * EXPONENTIAL_BACKOFF_BASE
                    if transport:
                        st.warning(MSG_CONNECTION_ISSUE.format(wait_time=wait_time) + f" ({attempt + 1}/{max_retries})")
                    else:
                        st.warning(f"⚠️ Error: {snipped[:400]}. {MSG_RETRYING} ({attempt + 1}/{max_retries})")
                    time.sleep(wait_time)
                    continue

                # Final attempt: fall back to direct Anthropic API (CrewAI timed out or hit rate limits)
                fb = self._direct_design_fallback(requirements_summary)
                if isinstance(fb, dict) and "error" not in fb:
                    return fb

                fb_err = fb.get("error", "") if isinstance(fb, dict) else str(fb)
                return {
                    "error": f"Design generation failed ({error_type})",
                    "solution": (
                        "CrewAI reported an error and the direct Anthropic fallback also failed. "
                        "Check ANTHROPIC_API_KEY, DEFAULT_MODEL in .env, network/VPN, and Anthropic status. "
                        "If you see 'execution timed out', try again or increase CrewAI task time limits."
                    ),
                    "raw_error": snipped,
                    "fallback_error": fb_err,
                    "fallback_raw": (fb.get("raw_error") if isinstance(fb, dict) else None),
                }
        
        return {"error": "Max retries exceeded. Please try again later."}


# ----------------------------
# CHAT ASSISTANT AGENT (CrewAI)
# ----------------------------
