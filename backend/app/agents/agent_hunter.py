"""
backend/app/agents/agent_hunter.py

Agent 2 — Resource Hunter. Parallel-fans-out across every CourseNode to pull raw
source material via youtube_tool.py and web_search_tool.py, respecting each tool's
own concurrency/circuit-breaker limits internally.
"""

import asyncio

from app.schemas.course_schemas import CourseGraph, ResourcePayload
from app.tools.web_search_tool import hunt_resource
from app.tools.youtube_tool import fetch_transcript


async def hunt_all_resources(graph: CourseGraph) -> dict[str, ResourcePayload]:
    """
    Fans out one hunt task per CourseNode (both a web search and a YouTube lookup),
    gathers everything, and returns it keyed by resource_id for the merge_resources
    reducer.

    Inputs:  graph (post CPM pruning + PCE bridging).
    Outputs: dict[str(resource_id), ResourcePayload] — the exact shape
             CourseGraphState.resources expects.
    """
    tasks = []
    for node in graph.nodes:
        # TODO: tasks.append(hunt_resource(query=node.title, node_id=node.node_id))
        # TODO: tasks.append(fetch_transcript(video_id=..., node_id=node.node_id))
        pass

    results: list[ResourcePayload] = await asyncio.gather(*tasks, return_exceptions=False)
    return {str(payload.resource_id): payload for payload in results}