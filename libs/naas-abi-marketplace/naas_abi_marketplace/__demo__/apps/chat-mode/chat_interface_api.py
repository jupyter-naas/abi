"""
ABI Chat Interface - API-based version
Clean, minimal chat interface using the ABI API instead of direct module loading.

It calls Nexus's OpenAI-compatible gateway (``/api/v1/chat/completions``, the
agent is the model) with your own personal API key: ``NEXUS_ACCESS_TOKEN``
(``abi_pk_...``, made in Nexus under Account, API keys). Nexus decides which
agents you may use (``module:UseAgent`` in a workspace). ``NEXUS_WORKSPACE_ID``
optionally names the workspace.

Conversations live in the session only. The gateway keeps the agent's memory
in a thread of its own, which the hidden marker of its replies names (see
``call_abi_api``): "New Chat" clears the messages, so the next prompt starts a
new thread. The page does not list threads from the database: a thread id is
the key to its conversation.
"""

import os
import re
from datetime import datetime

import requests
import streamlit as st

# Load environment
from dotenv import load_dotenv

load_dotenv()

# Page config
st.set_page_config(
    page_title="ABI Chat (API)", 
    page_icon="💬", 
    layout="centered"
)

# Apple-style CSS for chat messages
st.markdown("""
<style>
    /* Chat message styling */
    .chat-label {
        font-weight: 600;
        font-size: 0.9rem;
        color: #1d1d1f;
        margin-bottom: 4px;
        letter-spacing: -0.01em;
    }
    
    .chat-content {
        font-weight: 400;
        font-size: 1rem;
        color: #000000;
        line-height: 1.4;
        margin-top: 0;
        margin-bottom: 0;
    }
    
    /* User message styling */
    .user-label {
        color: #86868b;
        font-weight: 600;
        margin-bottom: 0px;
        display: block;
        line-height: 1.1;
    }
    
    /* Assistant message styling */
    .assistant-label {
        color: #86868b;
        font-weight: 600;
        margin-bottom: 0px;
        display: block;
        line-height: 1.1;
    }
    
    /* Reduce spacing in chat messages */
    .stChatMessage > div {
        gap: 0.5rem !important;
    }
    
    /* Streamlit chat message content spacing */
    .stChatMessage [data-testid="stMarkdownContainer"] p {
        margin-bottom: 0.25rem !important;
        margin-top: 0 !important;
    }
    
    .stChatMessage [data-testid="stMarkdownContainer"]:last-child p {
        margin-bottom: 0 !important;
    }
    
    /* Ensure consistent spacing for all chat message elements */
    .stChatMessage [data-testid="stMarkdownContainer"] {
        margin-bottom: 0.25rem !important;
    }
    
    .stChatMessage [data-testid="stMarkdownContainer"]:first-child {
        margin-bottom: 0.125rem !important;
    }
    
    /* Chat input styling - more aggressive selectors */
    [data-testid="stChatInput"] {
        border-radius: 8px !important;
        min-height: 80px !important;
    }
    
    [data-testid="stChatInput"] > div {
        border-radius: 8px !important;
        min-height: 80px !important;
    }
    
    [data-testid="stChatInput"] textarea {
        border-radius: 8px !important;
        min-height: 80px !important;
        height: 80px !important;
        resize: vertical !important;
    }
    
    /* Target all input elements in chat */
    .stChatInput * {
        border-radius: 8px !important;
    }
    
    /* Specific textarea targeting */
    textarea[data-testid="stChatInputTextArea"] {
        border-radius: 8px !important;
        min-height: 80px !important;
        height: 80px !important;
    }
    
    /* Reduce border radius on chat messages */
    .stChatMessage {
        border-radius: 8px !important;
    }
    
    .stChatMessage > div {
        border-radius: 8px !important;
    }
</style>
""", unsafe_allow_html=True)

# Configuration
ABI_API_BASE = os.getenv("ABI_API_BASE", "http://localhost:9879").rstrip("/")
GATEWAY = f"{ABI_API_BASE}/api/v1"
NEXUS_ACCESS_TOKEN = os.getenv("NEXUS_ACCESS_TOKEN")
NEXUS_WORKSPACE_ID = os.getenv("NEXUS_WORKSPACE_ID")

# Check if the personal API key is provided
if not NEXUS_ACCESS_TOKEN:
    st.error(
        "❌ NEXUS_ACCESS_TOKEN is required: your personal API key (abi_pk_...), "
        "made in Nexus under Account, API keys"
    )
    st.stop()

# Session state initialization
if 'messages' not in st.session_state:
    st.session_state.messages = []
if 'active_agent' not in st.session_state:
    st.session_state.active_agent = "Abi"

# Agent name mapping for @mentions (maps to actual API endpoint names)
AGENT_MAPPING = {
    "abi": "Abi", "claude": "Claude", "gemini": "Gemini", 
    "mistral": "Mistral", "chatgpt": "ChatGPT", "grok": "Grok",
    "llama": "Llama", "perplexity": "Perplexity", "qwen": "Qwen",
    "deepseek": "DeepSeek"
}

# Agent avatar URLs
AGENT_AVATARS = {
    "Abi": "https://naasai-public.s3.eu-west-3.amazonaws.com/abi-demo/ontology_ABI.png",
    "Claude": "https://naasai-public.s3.eu-west-3.amazonaws.com/abi/assets/claude.png",
    "Gemini": "https://naasai-public.s3.eu-west-3.amazonaws.com/abi/assets/gemini.png",
    "Mistral": "https://naasai-public.s3.eu-west-3.amazonaws.com/abi/assets/mistral.png",
    "ChatGPT": "https://naasai-public.s3.eu-west-3.amazonaws.com/abi/assets/chatgpt.jpg",
    "Grok": "https://naasai-public.s3.eu-west-3.amazonaws.com/abi/assets/grok.jpg",
    "Llama": "https://naasai-public.s3.eu-west-3.amazonaws.com/abi/assets/llama.jpeg",
    "Perplexity": "https://naasai-public.s3.eu-west-3.amazonaws.com/abi/assets/perplexity.png",
    "Qwen": "https://naasai-public.s3.eu-west-3.amazonaws.com/abi/assets/qwen.jpg",
    "DeepSeek": "https://naasai-public.s3.eu-west-3.amazonaws.com/abi/assets/deepseek.png"
}

# The marker the gateway ends each reply with: ``<!-- abi-chat:<id> -->``.
CHAT_MARKER = re.compile(r"\s*<!--\s*abi-chat:[0-9a-f]+\s*-->")


def shown(content: str) -> str:
    """A reply as the page shows it: without the gateway's thread marker,
    which stays in the message sent back to the gateway."""
    return CHAT_MARKER.sub("", content).strip()


def create_new_conversation():
    """Start a new conversation: no earlier reply, so no marker, and the
    gateway starts a new thread at the next prompt."""
    st.session_state.messages = []
    st.session_state.active_agent = "Abi"

def check_api_status() -> bool:
    """Check if the ABI API is running"""
    try:
        response = requests.get(f"{ABI_API_BASE}/health", timeout=3)
        return response.status_code == 200
    except Exception:
        return False

def call_abi_api(agent_name: str, prompt: str, history: list[dict] | None = None) -> dict:
    """Ask the agent through the Nexus gateway, as the owner of the personal API key.

    The gateway keeps the conversation. Each reply ends with a hidden marker,
    ``<!-- abi-chat:<id> -->``; the gateway finds it in an earlier assistant
    message of ``history`` and runs the agent on its thread ``openai-<id>``,
    with only the latest user message. Send the replies back unchanged: without
    the marker, each prompt starts a new thread and the agent forgets the
    conversation, with no error."""
    try:
        headers = {
            "Authorization": f"Bearer {NEXUS_ACCESS_TOKEN}",
            "Content-Type": "application/json",
            "User-Agent": "ABI-Streamlit-Chat/1.0"
        }
        
        # The agent is the model
        api_agent_name = AGENT_MAPPING.get(agent_name, agent_name.capitalize())
        data = {
            "model": api_agent_name,
            "messages": [*(history or []), {"role": "user", "content": prompt}],
            "stream": False,
        }
        params = {"workspace_id": NEXUS_WORKSPACE_ID} if NEXUS_WORKSPACE_ID else None
        
        response = requests.post(
            f"{GATEWAY}/chat/completions", json=data, headers=headers, params=params, timeout=120
        )
        
        if response.status_code == 200:
            choices = response.json().get("choices") or [{}]
            content = str((choices[0].get("message") or {}).get("content") or "")
            return {"success": True, "content": content}
        elif response.status_code == 401:
            return {"success": False, "error": "🔒 Authentication failed. Check your NEXUS_ACCESS_TOKEN (personal API key)."}
        elif response.status_code in (403, 404):
            return {"success": False, "error": f"❓ Agent '{agent_name}' is not one you may use."}
        else:
            return {"success": False, "error": f"❌ HTTP {response.status_code}: {response.text}"}
            
    except requests.exceptions.ConnectionError:
        return {"success": False, "error": f"❌ Cannot connect to ABI API at {ABI_API_BASE}.\n\n💡 **To fix this:**\n1. Open a terminal in the project root\n2. Run: `make api`\n3. Wait for the API to start, then try again"}
    except requests.exceptions.Timeout:
        return {"success": False, "error": f"⏱️ Timeout calling {agent_name} agent (>2 minutes). The agent might be processing a complex request. Try a simpler question or try again later."}
    except Exception as e:
        return {"success": False, "error": f"❌ Error: {e!s}"}

def process_user_input(user_input: str) -> tuple[str, str]:
    """Process user input and handle @mentions and natural language agent switching"""
    agent_name = st.session_state.active_agent
    original_agent = agent_name
    
    # Check for @mentions first
    mention_match = re.search(r'@(\w+)', user_input.lower())
    if mention_match:
        mentioned_agent = mention_match.group(1)
        if mentioned_agent in AGENT_MAPPING:
            # Update active agent
            agent_name = AGENT_MAPPING[mentioned_agent]
            st.session_state.active_agent = agent_name
            
            # Clean input (remove @mention)
            user_input_clean = re.sub(r'@\w+\s*', '', user_input).strip()
            if user_input_clean:
                user_input = user_input_clean
            else:
                user_input = f"Hello, I want to talk to {mentioned_agent}"
    else:
        # Check for natural language agent switching
        user_lower = user_input.lower()
        for agent_key, agent_value in AGENT_MAPPING.items():
            # Look for patterns like "talk to grok", "switch to claude", "use gemini", etc.
            patterns = [
                f"talk to {agent_key}",
                f"switch to {agent_key}",
                f"use {agent_key}",
                f"parlons a {agent_key}",  # French
                f"parler avec {agent_key}",  # French
                f"je veux parler a {agent_key}",  # French
            ]
            
            if any(pattern in user_lower for pattern in patterns):
                agent_name = agent_value
                st.session_state.active_agent = agent_name
                user_input = f"Hello, I'm now talking to {agent_key}"
                break
    
    # If agent changed, we'll need to rerun to update the sidebar
    if original_agent != agent_name:
        st.session_state.agent_switched = True
    
    return agent_name, user_input

def send_message(user_input: str):
    """Send message to ABI API and handle response"""
    # Process input and determine agent
    agent_name, processed_input = process_user_input(user_input)
    
    # The conversation so far, replies with their marker: it names the
    # gateway's thread, which holds the agent's memory (see call_abi_api)
    history = [
        {"role": m["role"], "content": m["content"]}
        for m in st.session_state.messages
        if m.get("role") in ("user", "assistant") and m.get("agent") != "system"
    ]
    
    # Add user message to chat
    st.session_state.messages.append({
        "role": "user",
        "content": user_input,
        "timestamp": datetime.now()
    })
    
    # Call API
    with st.spinner(f"{agent_name} is responding..."):
        result = call_abi_api(agent_name, processed_input, history)
    
    if result["success"]:
        # Clean response content (remove thinking tags, etc.)
        content = re.sub(r'<think>.*?</think>', '', result["content"], flags=re.DOTALL).strip()
        
        # Add assistant response to chat
        st.session_state.messages.append({
            "role": "assistant",
            "content": content,
            "agent": agent_name,
            "timestamp": datetime.now()
        })
    else:
        # Add error message
        st.session_state.messages.append({
            "role": "assistant",
            "content": result["error"],
            "agent": "system",
            "timestamp": datetime.now()
        })

    # If agent switched, rerun to update sidebar
    if st.session_state.get('agent_switched', False):
        st.session_state.agent_switched = False
        st.rerun()

# UI Layout - minimal

# Sidebar with active agent, API status, and conversation history
with st.sidebar:
    st.write(f"**Active: {st.session_state.active_agent}**")
    
    # API Status
    if check_api_status():
        st.success("✅ API Online")
    else:
        st.error("❌ API Offline")
        st.info("💡 Run `make api` in terminal to start")
    
    st.markdown("---")
    
    # Session-only conversations: a new chat starts a new gateway thread
    if st.button("➕ New Chat", key="new_chat"):
        create_new_conversation()
        st.rerun()


# Display messages
for msg in st.session_state.messages:
    if msg["role"] == "assistant":
        agent_name = msg.get('agent', 'unknown')
        if agent_name == "system":
            with st.chat_message("assistant"):
                st.error(msg['content'])
        else:
            # Get avatar URL for the agent
            avatar_url = AGENT_AVATARS.get(agent_name, None)
            with st.chat_message("assistant", avatar=avatar_url):
                st.markdown(f'<div class="assistant-label">{agent_name}:</div>', unsafe_allow_html=True)
                st.write(shown(msg["content"]))
    else:
        # User message with default user avatar
        with st.chat_message("user"):
            st.markdown('<div class="user-label">You:</div>', unsafe_allow_html=True)
            st.write(msg["content"])

# Chat input
if prompt := st.chat_input("Type a message or @ an agent..."):
    send_message(prompt)
    st.rerun()


