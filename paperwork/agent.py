import os
import sys
from typing import Annotated, Literal, TypedDict

from langchain_core.tools import tool
from langgraph.prebuilt import create_react_agent
from langchain_openai import ChatOpenAI

from .search import query_documents
from .utils import candidate_root, load_env_file

@tool
def paperwork_query(query: str) -> str:
    """
    Query the local paperwork/documents for information. 
    Use this tool IMMEDIATELY when the user asks about their own documents, files, personal data, IDs, taxes, or specific details found in their uploaded files.
    """
    # Resolve repo_root dynamically
    repo_root = candidate_root({os.getcwd()})
    return query_documents(repo_root, query)

@tool
def web_search(query: str) -> str:
    """
    Search the internet for information.
    Use this when the user asks for general knowledge, current events, external facts, or information not likely to be in their personal documents.
    """
    try:
        from tavily import TavilyClient
    except ImportError:
        return "Error: 'tavily-python' is not installed. Please install it to use web search."
    
    api_key = os.environ.get("TAVILY_API_KEY")
    if not api_key:
        return "Error: TAVILY_API_KEY environment variable is not set. Please set it to use web search."
        
    client = TavilyClient(api_key=api_key)
    try:
        response = client.search(query)
        return str(response)
    except Exception as e:
        return f"Error performing web search: {e}"

def build_agent():
    model_name = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
    base_url = os.environ.get("OPENAI_BASE_URL")
    api_key = os.environ.get("OPENAI_API_KEY")
    
    model = ChatOpenAI(
        model=model_name,
        base_url=base_url,
        api_key=api_key,
    )
    tools = [paperwork_query, web_search]
    
    system_prompt = (
        "You are a smart research assistant. "
        "You have access to the user's personal documents (via paperwork_query) and the internet (via web_search).\n\n"
        "CRITICAL INSTRUCTION:\n"
        "You MUST use the 'paperwork_query' tool to answer questions about the user's personal information, documents, IDs, taxes, or contracts. "
        "Do NOT refuse to answer because you 'don't have access'. You DO have access via this tool.\n\n"
        "STRATEGY:\n"
        "1. IDENTIFY ENTITIES FIRST: If the user asks about 'my' service (e.g., 'Does my insurance cover X?'), do NOT just search for 'insurance coverage X'. "
        "First, use 'paperwork_query' to find the *name* of the service (e.g. query 'What is the name of my health insurance?').\n"
        "2. CHECK LOCAL DOCS: Once you have the name (e.g. 'HealthCorp'), check if the local documents have the answer.\n"
        "3. FALLBACK TO WEB: If the local documents identify the provider but lack the specific details (like dental coverage), "
        "you MUST use 'web_search' with the specific provider name (e.g. 'HealthCorp dental cleaning coverage').\n"
        "4. CITATIONS: When using information from 'paperwork_query', preserve inline citations (e.g. [1]).\n"
        "5. SOURCES: You MUST include a '[Sources used]' section at the end. Combine the sources from 'paperwork_query' output AND any web searches you performed (e.g. 'Web: <search query>')."
    )
    
    agent = create_react_agent(model, tools, prompt=system_prompt)
    return agent

def main(repo_root: str, args: list[str]) -> int:
    if not args:
        print("Usage: paperwork research \"<question>\"")
        return 1
    
    query = args[0]
    print(f"Researching: '{query}'...")
    
    load_env_file(repo_root)

    agent = build_agent()
    inputs = {"messages": [("user", query)]}
    
    final_message = None
    for chunk in agent.stream(inputs, stream_mode="values"):
        message = chunk["messages"][-1]
        final_message = message
        
        if message.type == "ai" and getattr(message, "tool_calls", None):
             for tc in message.tool_calls:
                 print(f"  [Agent] Calling {tc['name']}...")

        if message.type == "tool":
            print(f"  [Tool] {message.name}: {message.content[:100]}...")
        elif message.type == "ai" and message.content:
            # Don't print the final answer yet, just intermediate thoughts if any
            pass

    if final_message and final_message.type == "ai":
        print("\n=== Answer ===\n")
        print(final_message.content)
        print("\n==============")
    
    return 0
