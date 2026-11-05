from openai import OpenAI, RateLimitError, APITimeoutError, APIConnectionError, OpenAIError
import math
import os
import time
import logging
from typing import Any, Dict, Optional
from benchmarking.telemetry import record_llm_call, raise_if_request_cancelled

import re as _re
import threading as _threading

try:  # BadRequestError exists in every openai>=1.0 release
    from openai import BadRequestError
except ImportError:  # pragma: no cover
    BadRequestError = OpenAIError

# --------------------------------------------------------------------------- #
# Model + client configuration (env only; nothing hardcoded per call site).    #
#   OPENAI_CHAT_MODEL        main chat model           (default gpt-6.1-sol)   #
#   OPENAI_SMALL_CHAT_MODEL  cheap/aux model           (default = chat model)  #
#   OPENAI_SAMPLING_PARAMS   auto | always | never     (default auto)          #
#   OPENAI_TIMEOUT_SECONDS   per-request timeout       (default: SDK default)  #
#   OPENAI_MAX_RETRIES       SDK-level retries         (default: SDK default)  #
# Values are read at call time, so /update_env_config and /load_state apply    #
# without a restart.                                                           #
# --------------------------------------------------------------------------- #
DEFAULT_OPENAI_CHAT_MODEL = "gpt-6.1-sol"
_MODEL_ID_RE = _re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/\-]{0,127}$")
_SAMPLING_PARAMS = ("temperature", "top_p", "presence_penalty", "frequency_penalty")
_SAMPLING_MODES = ("auto", "always", "never")
# model id -> sampling params the API rejected for that model (learned at runtime)
_UNSUPPORTED_PARAMS: Dict[str, set] = {}
_UNSUPPORTED_LOCK = _threading.Lock()
_warned_env: set = set()


def _warn_once(key: str, message: str) -> None:
    if key not in _warned_env:
        _warned_env.add(key)
        logging.warning(message)


def _clean_env(name: str) -> str:
    return (os.getenv(name) or "").strip().strip('"').strip("'").strip()


def _resolve_model_env(name: str, default: str) -> str:
    raw = _clean_env(name)
    if not raw:
        return default
    if not _MODEL_ID_RE.match(raw):
        _warn_once(f"{name}={raw!r}", f"{name}={raw!r} is not a valid model id; using {default!r}")
        return default
    return raw


def get_openai_chat_model() -> str:
    return _resolve_model_env("OPENAI_CHAT_MODEL", DEFAULT_OPENAI_CHAT_MODEL)


def get_openai_small_chat_model() -> str:
    return _resolve_model_env("OPENAI_SMALL_CHAT_MODEL", get_openai_chat_model())


def get_sampling_mode() -> str:
    raw = _clean_env("OPENAI_SAMPLING_PARAMS").lower() or "auto"
    if raw not in _SAMPLING_MODES:
        _warn_once(f"OPENAI_SAMPLING_PARAMS={raw!r}", f"OPENAI_SAMPLING_PARAMS={raw!r} is invalid; using 'auto'")
        return "auto"
    return raw


def _positive_number_env(name: str, cast):
    raw = _clean_env(name)
    if not raw:
        return None
    try:
        value = cast(raw)
    except ValueError:
        _warn_once(f"{name}={raw!r}", f"{name}={raw!r} is not a number; using the SDK default")
        return None
    if (cast is float and not math.isfinite(value)) or value < 0 or (cast is float and value == 0):
        _warn_once(f"{name}={raw!r}", f"{name}={raw!r} is out of range; using the SDK default")
        return None
    return value


def _build_client(key: str):
    kwargs: Dict[str, Any] = {"api_key": key}
    timeout = _positive_number_env("OPENAI_TIMEOUT_SECONDS", float)
    if timeout is not None:
        kwargs["timeout"] = timeout
    retries = _positive_number_env("OPENAI_MAX_RETRIES", int)
    if retries is not None:
        kwargs["max_retries"] = retries
    return OpenAI(**kwargs)


api_key = os.getenv('OPENAI_API_KEY')
if not api_key:
    print("Warning: OPENAI_API_KEY not found in environment variables")
    client = None
else:
    client = _build_client(api_key)

MAX_RETRIES = 3            # network / rate-limit retries
BACKOFF_SECS = 2           # exponential back-off base
OPENAI_PROVIDER = "openai"


def _rejected_sampling_param(exc: Exception) -> Optional[str]:
    """Return the sampling param a 400 complains about, if that is the cause."""
    body = getattr(exc, "body", None)
    param = code = None
    if isinstance(body, dict):
        err = body.get("error") if isinstance(body.get("error"), dict) else body
        param, code = err.get("param"), err.get("code")
    if param in _SAMPLING_PARAMS and code in ("unsupported_value", "unsupported_parameter", None):
        return param
    return None


def _chat_completions_create(**kwargs):
    """Single choke point for chat completions.

    Fills in the env model when the caller passes none, and copes with models
    that only accept default sampling (e.g. gpt-6.1-sol rejects temperature
    != 1 and any top_p != 1): in `auto` mode the rejected parameter is
    dropped, remembered for that model, and the call is retried once per
    parameter. `never` strips sampling params up front; `always` sends them
    unchanged (and lets the 400 surface).
    """
    # Client gone (see benchmarking.telemetry.cancel_request): stop before spending.
    raise_if_request_cancelled()
    if client is None:
        raise ValueError("OpenAI client not initialized. Please check your OPENAI_API_KEY in the environment variables.")
    kwargs = dict(kwargs)
    model = kwargs.get("model") or get_openai_chat_model()
    kwargs["model"] = model
    mode = get_sampling_mode()
    if mode == "never":
        for p in _SAMPLING_PARAMS:
            kwargs.pop(p, None)
    elif mode == "auto":
        with _UNSUPPORTED_LOCK:
            known = set(_UNSUPPORTED_PARAMS.get(model, ()))
        for p in known:
            kwargs.pop(p, None)
    for _ in range(len(_SAMPLING_PARAMS) + 1):
        raise_if_request_cancelled()
        try:
            return client.chat.completions.create(**kwargs)
        except BadRequestError as exc:
            param = _rejected_sampling_param(exc) if mode == "auto" else None
            if not param or param not in kwargs:
                raise
            with _UNSUPPORTED_LOCK:
                _UNSUPPORTED_PARAMS.setdefault(model, set()).add(param)
            logging.info(f"[openai] model {model!r} rejected {param!r}; retrying without it")
            kwargs.pop(param, None)
    raise_if_request_cancelled()
    return client.chat.completions.create(**kwargs)


def _create_chat_completion(*, stage: str, **kwargs):
    """Create chat completion and record usage telemetry."""
    kwargs.setdefault("model", get_openai_chat_model())
    response = _chat_completions_create(**kwargs)
    prompt_text = ""
    completion_text = ""
    try:
        prompt_text = "\n".join((m.get("content") or "") for m in kwargs.get("messages", []) if isinstance(m, dict))
    except Exception:
        prompt_text = ""
    try:
        completion_text = response.choices[0].message.content or ""
    except Exception:
        completion_text = ""
    record_llm_call(
        provider=OPENAI_PROVIDER,
        model=kwargs.get("model", "unknown"),
        usage=getattr(response, "usage", None),
        stage=stage,
        prompt_text=prompt_text,
        completion_text=completion_text,
    )
    return response

def reinitialize_openai_client():
    global client
    api_key = os.getenv('OPENAI_API_KEY')
    if not api_key:
        print("Warning: OPENAI_API_KEY not found in environment variables")
        client = None
    else:
        client = _build_client(api_key)
        print("OpenAI client reinitialized successfully")

def _retryable_openai_call(*, messages, temperature=0.3, top_p=1.0,
                           response_format: Optional[Dict[str, str]] = None) -> str:
    """
    Wrapper that retries transient OpenAI errors (RateLimitError, APIError, Timeout).
    Always returns the raw `content` string; never raises upwards.
    """
    if not client:
        logging.error("OpenAI client not initialized. Please check your OPENAI_API_KEY in the environment variables.")
        return ""
    
    model = get_openai_chat_model()
    for attempt in range(MAX_RETRIES):
        try:
            resp = _chat_completions_create(
                model=model,
                messages=messages,
                temperature=temperature,
                top_p=top_p,
                response_format=response_format,
            )
            record_llm_call(
                provider=OPENAI_PROVIDER,
                model=model,
                usage=getattr(resp, "usage", None),
                stage="_retryable_openai_call",
                prompt_text="\n".join((m.get("content") or "") for m in messages if isinstance(m, dict)),
                completion_text=(resp.choices[0].message.content or ""),
            )
            return resp.choices[0].message.content or ""
        except (RateLimitError, APITimeoutError, APIConnectionError) as e:
            logging.warning(f"[OpenAI attempt {attempt+1}/{MAX_RETRIES}] {e}")
            time.sleep(BACKOFF_SECS * (2 ** attempt))
            raise_if_request_cancelled()  # do not retry for a client that left
        except Exception as e:
            logging.exception(f"[OpenAI fatal] {e}")
            break
    return ""  # give up but keep pipeline alive

def determine_question_validity_openai(query, DETERMINE_QUESTION_VALIDITY_PROMPT):
    """
    OpenAI implementation for determining question validity.
    """
    if not client:
        raise ValueError("OpenAI client not initialized. Please check your OPENAI_API_KEY in the environment variables.")
    
    valid_question_response = _create_chat_completion(
        stage="determine_question_validity",
        model=get_openai_chat_model(),
        messages=[
            {"role": "system", "content": DETERMINE_QUESTION_VALIDITY_PROMPT},
            {"role": "user", "content": query},
        ],
        temperature=0.2,
        top_p=1,
    )

    return valid_question_response.choices[0].message.content

def query_generation_openai(query, GENERAL_QUERY_PROMPT, QUERY_CONTENTION_PROMPT, QUERY_CONTENTION_ENABLED):
    """
    OpenAI implementation for query generation.
    """
    if not client:
        raise ValueError("OpenAI client not initialized. Please check your OPENAI_API_KEY in the environment variables.")

    #### GENERAL QUERY
    general_query_response = _create_chat_completion(
        stage="query_generation_general",
        model=get_openai_chat_model(),
        messages=[
            {"role": "system", "content": GENERAL_QUERY_PROMPT},
            {"role": "user", "content": query},
        ],
        temperature=0.7,
        top_p=1,
    )

    general_query = general_query_response.choices[0].message.content
    
    if QUERY_CONTENTION_ENABLED:
        #### POINTS OF CONTENTION QUERIES
        poc_response = _create_chat_completion(
            stage="query_generation_contention",
            model=get_openai_chat_model(),
            messages=[
                {"role": "system", "content": QUERY_CONTENTION_PROMPT},
                {"role": "user", "content": query},
            ],
            temperature=0.6,
            top_p=1,
        )

        query_contention = poc_response.choices[0].message.content
        return general_query, query_contention
    else:
        # Skip contention queries when disabled
        query_contention = "Query contention disabled"
        return general_query, query_contention

def get_article_type_openai(abstract, ARTICLE_TYPE_PROMPT):
    """
    OpenAI implementation for determining article type.
    """
    if not client:
        raise ValueError("OpenAI client not initialized. Please check your OPENAI_API_KEY in the environment variables.")
    
    article_type_response = _create_chat_completion(
        stage="get_article_type",
        model=get_openai_chat_model(),
        messages=[
            {"role": "system", "content": ARTICLE_TYPE_PROMPT},
            {"role": "user", "content": f"Abstract: {abstract}"}
        ],
        temperature=0.1,
        top_p=1
    )

    article_type = article_type_response.choices[0].message.content.strip().lower()
    return article_type

def generate_content_from_pdf_openai(pdf_text, content_type="abstract", publication_type="study", 
                                   ABSTRACT_EXTRACTION_PROMPT=None, REVIEW_SUMMARY_PROMPT=None, STUDY_SUMMARY_PROMPT=None):
    """
    OpenAI implementation for generating content from PDF.
    """
    if not client:
        raise ValueError("OpenAI client not initialized. Please check your OPENAI_API_KEY in the environment variables.")
    
    # Select the appropriate prompt
    if content_type == "abstract":
        prompt = ABSTRACT_EXTRACTION_PROMPT
    elif content_type == "summary":
        if publication_type == "review":
            prompt = REVIEW_SUMMARY_PROMPT
        else:
            prompt = STUDY_SUMMARY_PROMPT
    else:
        raise ValueError("Invalid content_type. Choose 'abstract' or 'summary'.")

    # Make OpenAI API call
    response = _create_chat_completion(
        stage=f"generate_content_from_pdf_{content_type}",
        model=get_openai_chat_model(),
        messages=[
            {"role": "system", "content": prompt},
            {"role": "user", "content": f"Paper: {pdf_text}"}
        ],
        temperature=0.6,
        top_p=1
    )

    return response.choices[0].message.content.strip()

def section_match_openai(list_of_strings, RELEVANT_SECTIONS_PROMPT):
    """
    OpenAI implementation for section matching.
    """
    if not client:
        raise ValueError("OpenAI client not initialized. Please check your OPENAI_API_KEY in the environment variables.")
    
    list_of_strings_str = ', '.join(list_of_strings)

    relevant_sections_response = _create_chat_completion(
        stage="section_match",
        model=get_openai_small_chat_model(),
        messages=[
            {
                "role": "system",
                "content": RELEVANT_SECTIONS_PROMPT
            },
            {
                "role": "user",
                "content": list_of_strings_str
            }
        ],
        temperature=0.1,
        top_p=1
    )

    relevant_sections = relevant_sections_response.choices[0].message.content
    return relevant_sections

def generate_final_response_openai(all_relevant_articles, query, FINAL_RESPONSE_PROMPT, DISCLAIMER_TEXT):
    """
    OpenAI implementation for generating final response.
    """
    if not client:
        raise ValueError("OpenAI client not initialized. Please check your OPENAI_API_KEY in the environment variables.")

    # Human prompt for OpenAI
    human_prompt_response = f"""
    Evidence and Claims: {all_relevant_articles}
    User Question: {query}
    """

    # Generate response from OpenAI API
    output_response = _create_chat_completion(
        stage="generate_final_response",
        model=get_openai_chat_model(),
        messages=[
            {"role": "system", "content": FINAL_RESPONSE_PROMPT},
            {"role": "user", "content": human_prompt_response}
        ],
        temperature=0.5,
        top_p=1
    )

    # Extract response content
    output = output_response.choices[0].message.content
    final_output = f"{output}\n\n{DISCLAIMER_TEXT}"
    
    return final_output

def generate_code_from_content_openai(article_content, type, system_prompt_function_generator_list_search, system_prompt_function_generator_id_search, system_prompt_function_generator_clean_query=None):
    """
    OpenAI implementation for generating code from content.
    """
    if not client:
        raise ValueError("OpenAI client not initialized. Please check your OPENAI_API_KEY in the environment variables.")
    
    try:
        if type == "list_search":
            system_prompt = system_prompt_function_generator_list_search
        elif type == "id_search":
            system_prompt = system_prompt_function_generator_id_search
        elif type == "clean_query" and system_prompt_function_generator_clean_query:
            system_prompt = system_prompt_function_generator_clean_query
        else:
            system_prompt = system_prompt_function_generator_list_search
        
        response = _create_chat_completion(
            stage=f"generate_code_from_content_{type}",
            model=get_openai_chat_model(),
            messages=[
                {
                    "role": "system",
                    "content": system_prompt
                },
                {
                    "role": "user",
                    "content": f"Code/: {article_content}"
                }
            ],
            temperature=0.6,
            top_p=1
        )
        return response.choices[0].message.content
    except Exception as e:
        print(f"Error generating summary: {e}")
        return None

import json
import re
from typing import Optional

def generate_prompt_from_content_openai(
    article_content: str,
    prompt_type: str,
    system_prompts: dict,
    include_rationale: bool = False,
    max_self_retries: int = 1,
):
    """
    Enhanced OpenAI implementation for generating a domain-specific prompt with a public rationale.
    Returns: prompt_str or dict {"prompt":..., "rationale":[...]} if include_rationale True.
    """
    if not client:
        raise ValueError("OpenAI client not initialized. Please check your OPENAI_API_KEY.")

    # mapping of prompt types -> sample keys in system_prompts
    prompt_map = {
        "abstract": "ABSTRACT_EXTRACTION_PROMPT_SAMPLE",
        "study_summary": "STUDY_SUMMARY_PROMPT_SAMPLE",
        "review_summary": "REVIEW_SUMMARY_PROMPT_SAMPLE",
        "relevance": "RELEVANCE_CLASSIFIER_PROMPT_SAMPLE",
        "article_type": "ARTICLE_TYPE_PROMPT_SAMPLE",
        "final_response": "FINAL_RESPONSE_PROMPT_SAMPLE",
        "relevant_sections": "RELEVANT_SECTIONS_PROMPT_SAMPLE",
        "question_validity": "DETERMINE_QUESTION_VALIDITY_PROMPT_SAMPLE",
        "general_query": "GENERAL_QUERY_PROMPT_SAMPLE",
        "query_contention": "QUERY_CONTENTION_PROMPT_SAMPLE",
    }

    sample_key = prompt_map.get(prompt_type)
    if not sample_key or sample_key not in system_prompts:
        raise ValueError(f"Invalid or missing example prompt for type '{prompt_type}'")

    example_prompt = system_prompts[sample_key].strip()

    # Public rationale template that explains why the example has certain parts.
    # This is NOT internal chain-of-thought — it's a short, shareable plan the model can follow.
    RATIONALE_TEMPLATE = (
        "Public Rationale (2-4 bullets):\n"
        "- Identify domain & main goal of the example prompt (what task it solves).\n"
        "- Extract the structural pieces we must replicate (tone, required fields, output format).\n"
        "- Map example pieces to the new domain content (which sections change, which stay).\n"
        "- Produce final prompt that mirrors example structure and enforces exact output rules.\n"
    )

    # High-level system instruction that asks model to produce JSON only
    system_prompt = f"""
You are a professional Prompt Engineer building *reusable, expert-level prompts* for the Nerd system.
Study the Example Prompt and its PUBLIC RATIONALE below. Use that structure, tone, examples, and format exactly — but produce an original prompt tailored to the user's DOMAIN CONTENT provided.

EXAMPLE PROMPT (style + format reference):
{example_prompt}

{RATIONALE_TEMPLATE}

REQUIREMENTS for your OUTPUT:
1. Output MUST be valid JSON only (no surrounding commentary). The JSON schema:
   {{
     "rationale": ["short bullet 1", "short bullet 2"],   // optional; include up to 4 bullets (public, non-sensitive)
     "prompt": "<the new prompt text EXACTLY in the same style/format as the example>"
   }}
2. "prompt" MUST start with the new prompt text and match the example's structure (sections, examples, tone).
3. If include_rationale=False, you may still produce rationale inside the JSON but the caller will ignore it.
4. After composing the prompt, run a 1-line self-check inside the generation (model-internal) that verifies:
   - Format preserved (same sections),
   - Output is only the JSON object (no extra text),
   - Prompt follows the domain constraints.
   If any check fails, automatically revise and produce the corrected JSON.
5. Temperature should be low for determinism (we will pass low temperature from the client).

Now read the user-supplied DOMAIN CONTENT and generate the JSON described above.
"""

    # Build user message with domain content and caller preferences
    user_message = f"""
<DOMAIN_CONTENT>
{article_content.strip()}
</DOMAIN_CONTENT>

Return ONLY the JSON described in the system instructions.
"""

    # single-call self-revision approach; low temperature for repeatability
    response = _create_chat_completion(
        stage=f"generate_prompt_from_content_{prompt_type}",
        model=get_openai_chat_model(),
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ],
        temperature=0.2,
        top_p=0.95,
        presence_penalty=0,
        frequency_penalty=0,
        # optionally set max_tokens to a limit you prefer
    )

    raw = response.choices[0].message.content.strip()

    # extract JSON (strip backticks if present)
    # remove leading/trailing backticks or markdown fences
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE).strip()

    # Some models might escape quotes; attempt JSON loads with a couple heuristics
    parsed = None
    try:
        parsed = json.loads(cleaned)
    except Exception:
        # heuristic: find first '{' and last '}' and try to parse substring
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            substring = cleaned[start:end+1]
            try:
                parsed = json.loads(substring)
            except Exception as e:
                # give helpful debug (will be logged in server error)
                raise ValueError(f"Failed to parse JSON output from LLM. Raw output:\n{raw}\n\nParse error: {e}")
        else:
            raise ValueError(f"Failed to parse JSON output from LLM. Raw output:\n{raw}")

    # Validate minimal schema
    if "prompt" not in parsed:
        raise ValueError(f"LLM JSON missing required 'prompt' field. Parsed JSON:\n{parsed}")

    # Return depending on include_rationale
    if include_rationale:
        return parsed
    else:
        return parsed["prompt"]
