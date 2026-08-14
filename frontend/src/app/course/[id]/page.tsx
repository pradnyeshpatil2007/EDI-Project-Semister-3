/**
 * frontend/src/app/course/[id]/page.tsx
 *
 * Interactive workspace: DAG tree + lesson reader + quiz gate, composed together.
 * Owns activeNodeId as top-level state and fetches course_graph on mount.
 */

"use client";

import { useEffect, useState } from "react";
import type { CourseGraph, NodeContentResponse } from "@/types";
import { openNode } from "@/lib/api_client";
import DagCanvas from "@/components/dag/DagCanvas";
import LessonViewer from "@/components/content/LessonViewer";
import QuizGate from "@/components/quiz/QuizGate";

export default function CourseWorkspacePage({ params }: { params: { id: string } }) {
  const [courseGraph, setCourseGraph] = useState<CourseGraph | null>(null);
  const [activeNodeId, setActiveNodeId] = useState<string | null>(null);
  const [activeContent, setActiveContent] = useState<NodeContentResponse | null>(null);

  useEffect(() => {
    // TODO: fetch full CourseGraph for params.id (needs a GET /api/course/{id} route
    //       — not templated yet in routes_course.py; add it if you need this on refresh)
  }, [params.id]);

  async function handleNodeSelect(nodeId: string) {
    setActiveNodeId(nodeId);
    // TODO: const content = await openNode(params.id, nodeId); setActiveContent(content);
    // TODO: catch 423 -> show "still locked" state instead of throwing
  }

  // TODO: layout: <DagCanvas .../> sidebar + <LessonViewer .../> / <QuizGate .../> main pane
  //       depending on the active node's status (ASSESSMENT -> QuizGate, else LessonViewer)
  return null;
}