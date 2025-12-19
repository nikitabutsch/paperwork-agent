# paperwork-agent
## Example usage:
```bash
$ paperwork research "What is my tax number?"
Researching: 'What is my tax number?'...
  [Agent] Calling paperwork_query...
  [Tool] paperwork_query: The tax number found in the provided documents is "123/456/7890"...

=== Answer ===

Your tax number is "123/456/7890" as found in your documents [1].

[Sources used]:
1. taxes/2023/Tax_Assessment_2023.pdf
```

```bash
$ paperwork research "Does my health insurance cover dental cleaning?"
Researching: 'Does my health insurance cover dental cleaning?'...
  [Agent] Calling paperwork_query...
  [Tool] paperwork_query: The user is insured with HealthCorp (Member ID: 12345)...
  [Agent] Calling web_search...
  [Tool] web_search: HealthCorp covers professional dental cleaning (PZR) up to $50 per year...

=== Answer ===

Yes, HealthCorp covers professional dental cleaning (PZR) up to $50 per year.
I confirmed you are eligible based on your 'Standard Plus' plan found in your documents [1].

[Sources used]:
1. health/Policy_2024.pdf
2. Web: HealthCorp dental cleaning coverage 2024
```

---

**Paperwork Agent** is a local-first "bureaucracy agent" that lives in your terminal. It ingests your messy folders of PDFs, scans, and contracts, and turns them into a knowledgeable assistant that can answer questions about your life.

It doesn't just "search keywords". It **reads**, **understands**, and **reasons** about your documents.

### The Agentic Idea

Most "chat with PDF" tools just dump text into a vector database and hope for the best. Paperwork Agent is different. It uses an **agentic workflow** (ReAct pattern) to actively research your question.

1.  **It has tools**: It can query your document index (`paperwork_query`) and search the web (`web_search`) for context.
2.  **It thinks**: "I found a tax number, but is it the current one? Let me check the date on that document."
3.  **It protects**: It has a built-in "Safe Store" to mask sensitive data (IBANs, Tax IDs) before sending anything to an LLM, unmasking it only locally for the final answer.

### Tech Stack

*   **[LangGraph](https://langchain-ai.github.io/langgraph/)**: For orchestrating the agent's reasoning loops and state.
*   **[OpenAI](https://openai.com/)**: Currently uses GPT-4o for high-quality reasoning and extraction.
*   **[Tavily](https://tavily.com/)**: For connecting your personal data with real-world knowledge (e.g., checking if a contract clause is standard).
*   **[OCRmyPDF](https://ocrmypdf.readthedocs.io/)**: For turning scanned PDFs into searchable text.


### Getting Started

#### 1. Install

Clone the repo and install the dependencies.

```bash
# Create a virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install in editable mode
pip install -e .
```

#### 2. Configure

Create a `.env` file with your API keys:

```bash
OPENAI_API_KEY="sk-..."
TAVILY_API_KEY="tvly-..."
```

#### 3. Mask Sensitive Data (Optional)

If you want to redact sensitive info (like IBANs) before sending data to the cloud:

```bash
$ paperwork safe add
> Enter key (e.g. 'iban'): tax_id
> Enter value to redact: 123/456/789
> Added 'tax_id' to safe store.
```

#### 4. Ingest Your Life

Put your PDFs in the `data/` folder. You can organize them however you want (e.g., `data/taxes`, `data/health`, `data/apartment`).

Then run the update pipeline to OCR, extract, and index everything:

```bash
paperwork update
```

#### 5. Ask Questions

```bash
paperwork research "When does my passport expire?"
```

### Privacy & Local-First

*   **Your Data stays in `data/`**: We never move, rename, or modify your original files.
*   **Derived Data in `derived/`**: All OCR text, summaries, and embeddings live here. You can delete it anytime to reset.
*   **The "Safe Store" (`paperwork safe`)**:
    This is a critical feature for using cloud LLMs with personal data. You can define sensitive facts (like your Tax ID, IBAN, or Passport Number) that are **redacted** from documents *before* they are sent to OpenAI.

    ```bash
    $ paperwork safe add
    > Key: tax_id
    > Value: 123/456/789
    > Added 'tax_id' to safe store.
    ```

    When the agent reads a document containing `123/456/789`, it sees `[SAFE:tax_id]` instead. The value is only unmasked **locally** on your machine when the final answer is displayed to you. This ensures your most sensitive secrets never exist in the model's context window.

### Commands

*   `paperwork update`: Process new files.
*   `paperwork research "<query>"`: Ask the agent a question.
*   `paperwork query "<query>"`: Simple semantic search (no agentic reasoning).
*   `paperwork safe`: Manage sensitive data redaction.
