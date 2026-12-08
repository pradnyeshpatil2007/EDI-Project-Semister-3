"""
backend/tests/test_document_grounding_live.py

Live API test validating the complete document ingestion, topic mismatch detection,
topic auto-inference, and document-grounded curriculum generation.

ZERO MOCKS: All tests execute real Gemini calls through llm_gateway.
"""

import asyncio
import os
import sys
from uuid import uuid4

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

# Ensure backend root is in sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.schemas.course_schemas import (
    UserProfile,
    DepthLevel,
    SourceType,
)
from app.tools.document_extractor import process_uploaded_files
from app.agents.agent_syllabus import assess_topic_scope, generate_syllabus
from app.agents.agent_hunter import hunt_all_resources
from app.agents.agent_personalizer import generate_lesson
from pathlib import Path


async def main():
    profile = UserProfile(
        user_id=uuid4(),
        academic_status_and_age="Undergraduate Electrical & Computer Engineering, 20",
        interests_and_analogies=["Embedded Systems", "Hardware Hacking"],
        learning_habits="Prefers hardware schematics, registers, and bottom-up physical intuition",
    )

    # -------------------------------------------------------------------------
    # PART 1: Ingest Sample Study Materials on Digital Logic & Microprocessors
    # -------------------------------------------------------------------------
    print("\n" + "=" * 70)
    print("PART 1: Ingesting Sample Notes on Digital Logic & Microprocessors")
    print("=" * 70)

    sample_dld_content = (
        "# Digital Logic Design & Microprocessor Fundamentals\n\n"
        "## Unit 1: Boolean Algebra and Basic Logic Gates\n"
        "Boolean algebra forms the foundation of digital circuit design. The primary primitive gates are AND, OR, and NOT (inverter).\n"
        "De Morgan's Laws state that NOT(A AND B) = (NOT A) OR (NOT B), and NOT(A OR B) = (NOT A) AND (NOT B).\n"
        "NAND and NOR gates are universal gates because any boolean function can be realized using only NAND or only NOR gates.\n\n"
        "## Unit 2: Combinational Circuit Design and Karnaugh Maps\n"
        "Combinational circuits have outputs that depend purely on current inputs with no internal memory.\n"
        "Karnaugh Maps (K-Maps) provide a visual method to minimize Sum-of-Products (SOP) expressions up to 6 variables.\n"
        "Key combinational components include half-adders, full-adders, multiplexers (MUX), and decoders.\n\n"
        "## Unit 3: Sequential Logic and Flip-Flops\n"
        "Sequential circuits incorporate feedback and memory. Basic bistable multivibrators include SR latches, D flip-flops, and JK flip-flops.\n"
        "Master-slave configurations prevent race-around conditions in level-triggered JK flip-flops.\n"
        "Synchronous counters update all flip-flop states simultaneously on the clock edge, avoiding ripple propagation delay.\n\n"
        "## Unit 4: Microprocessor Architecture & 8085/8086 Instruction Cycles\n"
        "A microprocessor contains an Arithmetic Logic Unit (ALU), register array (Accumulator, B, C, D, E, H, L), Program Counter (PC), and Stack Pointer (SP).\n"
        "Instruction execution follows the Fetch, Decode, and Execute cycle governed by the system clock.\n"
        "Memory-mapped I/O treats external peripheral devices as memory locations, whereas Direct I/O uses dedicated IN/OUT instructions.\n"
    )

    session_id = uuid4().hex[:12]
    temp_dir = Path("logs/materials") / session_id / "raw"
    temp_dir.mkdir(parents=True, exist_ok=True)
    sample_file_path = temp_dir / "digital_logic_and_microprocessors.md"
    sample_file_path.write_text(sample_dld_content, encoding="utf-8")

    sid, manifest = process_uploaded_files(
        saved_files=[(sample_file_path, "digital_logic_and_microprocessors.md")],
        session_id=session_id,
    )

    print(f"Manifest created: {len(manifest.files)} files, {len(manifest.sections)} sections, {manifest.total_chunks} chunks")
    print(f"Detected topic from notes: {manifest.detected_topic}")
    assert len(manifest.sections) >= 3
    assert manifest.total_chunks >= 1

    # -------------------------------------------------------------------------
    # PART 2: Scenario 1 - Topic Mismatch Detection (User entered "C++", uploaded Logic Design notes)
    # -------------------------------------------------------------------------
    print("\n" + "=" * 70)
    print("PART 2: Testing Topic Mismatch Detection (Real Gemini API Call)")
    print("User Topic: 'C++' vs Uploaded Material: 'Digital Logic & Microprocessors'")
    print("=" * 70)

    scope_mismatch = await assess_topic_scope(
        topic="C++",
        profile=profile,
        time_budget_minutes=60,
        is_infinite_budget=False,
        document_manifest=manifest,
    )

    print(f"Mismatch Detected: {scope_mismatch.is_mismatch}")
    print(f"Needs Clarification: {scope_mismatch.needs_clarification}")
    print(f"Mismatch Reasoning / Explanation: {scope_mismatch.reasoning}")
    if scope_mismatch.mismatch_details:
        print(f"  User Topic: {scope_mismatch.mismatch_details.user_topic}")
        print(f"  Material Topic: {scope_mismatch.mismatch_details.material_topic}")
        print(f"  Suggested Options: {scope_mismatch.mismatch_details.suggested_options}")

    assert scope_mismatch.is_mismatch is True, "System MUST detect the semantic conflict between C++ and Logic Design notes"
    assert scope_mismatch.needs_clarification is True, "System MUST stop and demand clarification"
    assert scope_mismatch.mismatch_details is not None
    assert len(scope_mismatch.mismatch_details.suggested_options) >= 2
    print("[PASS] Scenario 1: Topic Mismatch correctly detected and generation stopped!")

    # -------------------------------------------------------------------------
    # PART 3: Scenario 2 - Topic Auto-Inference when topic is blank
    # -------------------------------------------------------------------------
    print("\n" + "=" * 70)
    print("PART 3: Testing Blank Topic Auto-Inference (Real Gemini API Call)")
    print("Topic: '' (Empty string)")
    print("=" * 70)

    scope_inferred = await assess_topic_scope(
        topic="",
        profile=profile,
        time_budget_minutes=45,
        is_infinite_budget=False,
        document_manifest=manifest,
    )

    print(f"Mismatch: {scope_inferred.is_mismatch}")
    print(f"Inferred Topic: {scope_inferred.inferred_topic}")
    assert scope_inferred.is_mismatch is False, "Blank topic with valid notes is not a conflict"
    effective_topic = scope_inferred.inferred_topic or manifest.detected_topic
    assert effective_topic is not None and len(effective_topic) > 0
    print(f"[PASS] Scenario 2: Successfully auto-inferred topic: '{effective_topic}'")

    # -------------------------------------------------------------------------
    # PART 4: Scenario 3 - Document-Grounded Syllabus & Lesson Generation
    # -------------------------------------------------------------------------
    print("\n" + "=" * 70)
    print("PART 4: Testing Grounded Syllabus & Lesson Generation (Real Gemini API Call)")
    print("=" * 70)

    course_graph = await generate_syllabus(
        topic="Digital Logic Design and Microprocessors",
        profile=profile,
        time_budget_minutes=60,
        is_infinite_budget=False,
        document_manifest=manifest,
    )

    print(f"Total Course Nodes: {len(course_graph.nodes)}")
    grounded_nodes = [n for n in course_graph.nodes if n.document_reference is not None]
    print(f"Grounded Nodes with document_reference: {len(grounded_nodes)}")
    for node in course_graph.nodes[:5]:
        doc_tag = f"[DOC: {node.document_reference.file_name} - {node.document_reference.section_titles}]" if node.document_reference else "[NO DOC]"
        print(f"  - ({node.node_id}) {node.title} {doc_tag}")

    assert len(course_graph.nodes) >= 3, "Curriculum should have at least orientation + chapters"
    assert len(grounded_nodes) > 0, "Curriculum chapters MUST be grounded in the uploaded document manifest"

    # Pick a grounded node and test Resource Hunter (Agent 2)
    target_node = grounded_nodes[0]
    print(f"\nHunting resources for course DAG with grounded node: '{target_node.title}'...")
    resources_dict = await hunt_all_resources(course_graph)
    node_resources = [r for r in resources_dict.values() if r.node_id == target_node.node_id]
    doc_resources = [r for r in node_resources if r.source_type == SourceType.USER_DOCUMENT]
    print(f"Total node resources: {len(node_resources)}, USER_DOCUMENT resources: {len(doc_resources)}")
    assert len(doc_resources) > 0, "Resource Hunter MUST include USER_DOCUMENT sources for grounded nodes"

    # Test Personalizer (Agent 3) generating lesson grounded in uploaded notes
    print(f"\nAuthoring personalized lesson for '{target_node.title}'...")
    lesson_content = await generate_lesson(
        node_id=target_node.node_id,
        sources=node_resources,
        profile=profile,
        depth=DepthLevel.STANDARD,
        node_title=target_node.title,
    )
    print(f"Lesson Markdown Length: {len(lesson_content.markdown_body)} characters")
    print(f"Visuals count: {len(lesson_content.visuals)}")
    print(f"Snippet: {lesson_content.markdown_body[:300]}...")
    assert len(lesson_content.markdown_body) > 100
    print("[PASS] Scenario 3: Successfully generated document-grounded syllabus, resources, and lesson!")

    # -------------------------------------------------------------------------
    # PART 5: Scenario 4 - Backward Compatibility (No documents uploaded)
    # -------------------------------------------------------------------------
    print("\n" + "=" * 70)
    print("PART 5: Testing Backward Compatibility (No materials uploaded)")
    print("=" * 70)

    course_graph_standard = await generate_syllabus(
        topic="Introduction to Python",
        profile=profile,
        time_budget_minutes=30,
        is_infinite_budget=False,
        document_manifest=None,
    )
    print(f"Standard course generated with {len(course_graph_standard.nodes)} nodes.")
    assert len(course_graph_standard.nodes) >= 3
    print("[PASS] Scenario 4: Backward compatibility intact!")

    print("\n" + "=" * 70)
    print("ALL REAL GEMINI API TESTS PASSED SUCCESSFULLY! ZERO MOCKS.")
    print("=" * 70)


if __name__ == "__main__":
    asyncio.run(main())
