from langchain_groq import ChatGroq

# Groq has two limits. Per minute (8,000 tokens, about 2-3 emails): it says how many seconds to
# wait, and the client waits that long before each retry. Per day (100 requests): the wait is far
# too long, so the retries run out within about 30 seconds and the pipeline stops until the next run.
MAX_RETRIES = 6

llm = ChatGroq(model="openai/gpt-oss-120b", temperature=0, max_retries=MAX_RETRIES)
