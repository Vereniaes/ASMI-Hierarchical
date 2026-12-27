# Todo:
# -> assemble hub-and-spoke Hierarchical StateGraph matching Figure 3.3
# -> connect specialist workers back to central Supervisor Agent via fixed edges
# -> support bounded re-delegation edge from Synthesizer back to Supervisor Agent

from langgraph.graph import END, START, StateGraph

from src.nodes.doc_node import doc_node
from src.nodes.sql_node import sql_node
from src.nodes.supervisor_node import supervisor_node
from src.nodes.synthesizer_node import synthesizer_node
from src.services.state import AgentState


# --- Routing Functions --------------------------------------------------------

def route_from_supervisor(state: AgentState) -> str:
    """Route from Supervisor Agent to a specialist worker, synthesizer, or safe END."""
    if state.get("stopped_reason"):
        return END
    target = state.get("next_worker", "synthesizer")
    if target in ("sql_agent", "doc_agent", "synthesizer"):
        return target
    return END


def route_from_synthesizer(state: AgentState) -> str:
    """Return to Supervisor Agent when evidence is lacking, otherwise terminate at END."""
    if state.get("stopped_reason"):
        return END
    if state.get("needs_re_delegation"):
        return "supervisor"
    return END


# --- end of Routing Functions -------------------------------------------------


# --- Graph Builder ------------------------------------------------------------

# Purpose : Build and compile the hub-and-spoke Hierarchical Agentic RAG graph
# Input   : none
# Output  : compiled LangGraph runnable
# Why/Note: Workers always report back to Supervisor Agent per Figure 3.3 Manager Pattern
def build_hierarchical_workflow():
    """Compile the LangGraph StateGraph for ASMI Hierarchical Architecture."""
    graph = StateGraph(AgentState)

    graph.add_node("supervisor", supervisor_node)
    graph.add_node("sql_agent", sql_node)
    graph.add_node("doc_agent", doc_node)
    graph.add_node("synthesizer", synthesizer_node)

    graph.add_edge(START, "supervisor")
    graph.add_conditional_edges(
        "supervisor",
        route_from_supervisor,
        {
            "sql_agent": "sql_agent",
            "doc_agent": "doc_agent",
            "synthesizer": "synthesizer",
            END: END,
        },
    )
    graph.add_edge("sql_agent", "supervisor")
    graph.add_edge("doc_agent", "supervisor")
    graph.add_conditional_edges(
        "synthesizer",
        route_from_synthesizer,
        {
            "supervisor": "supervisor",
            END: END,
        },
    )

    return graph.compile()


# --- end of Graph Builder -----------------------------------------------------
