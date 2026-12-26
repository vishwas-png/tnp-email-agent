from functools import lru_cache

from langchain_groq import ChatGroq


@lru_cache(maxsize=1)
def get_llm():
    # Low reasoning effort: these are short tasks, and hidden reasoning also uses the token quota.
    return ChatGroq(model="openai/gpt-oss-120b", temperature=0, reasoning_effort="low",
                    max_tokens=1200, timeout=30, max_retries=1)
