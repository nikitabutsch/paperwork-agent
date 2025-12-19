import json
import math
import os
from typing import Any, Dict, List, Tuple

from .security import SafeStore

EMBEDDING_MODEL = os.environ.get("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
GENERATION_MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")

def get_embedding(text: str, client: Any) -> List[float]:
    text = text.replace("\n", " ")
    return client.embeddings.create(input=[text], model=EMBEDDING_MODEL).data[0].embedding

def cosine_similarity(v1: List[float], v2: List[float]) -> float:
    dot_product = sum(a * b for a, b in zip(v1, v2))
    magnitude1 = math.sqrt(sum(a * a for a in v1))
    magnitude2 = math.sqrt(sum(b * b for b in v2))
    if magnitude1 == 0 or magnitude2 == 0:
        return 0.0
    return dot_product / (magnitude1 * magnitude2)

def load_summaries(derived_dir: str) -> List[Dict[str, Any]]:
    summaries = []
    summaries_dir = os.path.join(derived_dir, "summaries")
    for root, _, files in os.walk(summaries_dir):
        for file in files:
            if file.endswith(".json"):
                path = os.path.join(root, file)
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        # Add path for reference
                        data["_path"] = path
                        summaries.append(data)
                except Exception:
                    continue
    return summaries

def build_index(summaries: List[Dict[str, Any]], client: Any, existing_index: List[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    if existing_index is None:
        existing_index = []
        
    # Map doc_id to existing embedding
    existing_map = {item["doc_id"]: item["embedding"] for item in existing_index}
    
    index = []
    to_embed = []
    
    # Separate existing vs new
    for summary in summaries:
        doc_id = summary.get("doc_id")
        if doc_id in existing_map:
            index.append({
                "doc_id": doc_id,
                "embedding": existing_map[doc_id],
                "summary": summary
            })
        else:
            to_embed.append(summary)
            
    if not to_embed:
        return index

    print(f"Indexing {len(to_embed)} new documents...")
    for summary in to_embed:
        # Construct a text representation for embedding
        # We use notes and metadata values
        context = summary.get("summary", {}).get("context", {})
        notes = context.get("notes", "")
        metadata = context.get("metadata", {})
        
        # Convert metadata to string
        meta_str = " ".join(f"{k}: {v}" for k, v in metadata.items() if v)
        
        # Also include dynamic facts
        dynamic = context.get("dynamic", [])
        facts_str = " ".join(f"{f.get('key')}: {f.get('value')}" for f in dynamic)
        
        text_to_embed = f"{notes}\n{meta_str}\n{facts_str}"
        
        embedding = get_embedding(text_to_embed, client)
        index.append({
            "doc_id": summary.get("doc_id"),
            "embedding": embedding,
            "summary": summary # Store summary directly in index for simplicity in this step
        })
    return index

def search(query: str, index: List[Dict[str, Any]], client: Any, k: int = 5) -> List[Dict[str, Any]]:
    query_embedding = get_embedding(query, client)
    
    scored_docs = []
    for item in index:
        score = cosine_similarity(query_embedding, item["embedding"])
        scored_docs.append((score, item))
    
    # Sort by score descending
    scored_docs.sort(key=lambda x: x[0], reverse=True)
    
    return [item for score, item in scored_docs[:k]]

def generate_answer(query: str, relevant_docs: List[Dict[str, Any]], client: Any) -> str:
    context_str = ""
    for i, doc in enumerate(relevant_docs, 1):
        summary_content = doc["summary"].get("summary", {})
        doc_id = doc["doc_id"]
        context_str += f"--- Document {i} (ID: {doc_id}) ---\n{json.dumps(summary_content, indent=2)}\n\n"
    
    prompt = f"""You are a helpful assistant answering questions based on the provided document summaries.
    
User Query: {query}

Relevant Documents:
{context_str}

Instructions:
1. Answer the user's query using ONLY the information from the provided documents.
2. If the information is not found in the documents, state that you cannot find the information.
3. Cite the Document Number (e.g. [1]) when providing specific facts.
4. Answer in the same language as the User Query.
5. If a value appears to be a placeholder (e.g. in brackets like [VALUE]), treat it as the real value and output it directly.
"""

    response = client.chat.completions.create(
        model=GENERATION_MODEL,
        messages=[
            {"role": "system", "content": "You are a helpful assistant."},
            {"role": "user", "content": prompt}
        ],
        temperature=0
    )
    
    return response.choices[0].message.content

def query_documents(repo_root: str, query_text: str) -> str:
    from openai import OpenAI
    from .utils import load_config
    
    cfg = load_config(repo_root)
    derived_dir = cfg["derived_dir"]
    
    # Initialize SafeStore
    safe_store = SafeStore.from_repo(repo_root)
    
    # Setup OpenAI client
    # Support optional organization/project for project-scoped keys
    org = os.environ.get("OPENAI_ORG_ID") or os.environ.get("OPENAI_ORGANIZATION")
    project = os.environ.get("OPENAI_PROJECT")
    base_url = os.environ.get("OPENAI_BASE_URL")
    api_key = os.environ.get("OPENAI_API_KEY")
    
    kwargs = {"api_key": api_key}
    if base_url:
        kwargs["base_url"] = base_url
    if org:
        kwargs["organization"] = org
    if project:
        kwargs["project"] = project
    client = OpenAI(**kwargs)
    
    # 1. Load Data
    summaries = load_summaries(derived_dir)
    if not summaries:
        return "No summaries found. Run 'paperwork update' first."

    # 2. Build Index (In-memory for now, could be cached to disk)
    # Check if we have a cached index
    index_path = os.path.join(derived_dir, "embeddings.json")
    cached_index = []
    
    if os.path.exists(index_path):
        try:
            with open(index_path, "r", encoding="utf-8") as f:
                cached_index = json.load(f)
        except Exception:
            cached_index = []
            
    # Build index incrementally
    index = build_index(summaries, client, existing_index=cached_index)
    
    # Save index (without the full summary object to save space)
    cache_data = [{"doc_id": item["doc_id"], "embedding": item["embedding"]} for item in index]
    with open(index_path, "w", encoding="utf-8") as f:
        json.dump(cache_data, f)
            
    # 3. Search
    # print(f"Searching for: '{query_text}'...")
    results = search(query_text, index, client, k=5)
    
    if not results:
        return "No relevant documents found."

    # 4. Generate
    # print("Generating answer...")
    answer = generate_answer(query_text, results, client)
    
    # Unmask the answer
    final_answer = safe_store.unmask_text(answer)
    
    # Append sources
    sources_text = "\n\n[Sources used]:\n" + "\n".join(f"{i}. {doc['doc_id']}" for i, doc in enumerate(results, 1))
    
    return final_answer + sources_text

def run_query(repo_root: str, query_text: str) -> None:
    print(f"Searching for: '{query_text}'...")
    answer = query_documents(repo_root, query_text)
    print("\n=== Answer ===\n")
    print(answer)
    print("\n==============")
