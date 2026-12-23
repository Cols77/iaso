export type Workspace = { project: {name: string; root: string} };
export type Study = { slug: string; title: string; topic: string; step: string; loop: string; why: string; status: 'new' | 'opened' | 'known' | 'deeper'; body?: string; changed?: string; stage?: 'sketch' | 'plan' | 'delivery'; version?: string; parts?: string[]; comments?: Comment[]; clips?: Record<string, Clip> };
export type Comment = { id: string; part: string; text: string; read: boolean };
export type Clip = { state: '' | 'rendering' | 'checking' | 'ready' | 'failed'; reason: string; revisions: number };
export type Understanding = { text: string; knows: string[]; needs: string[] };
export type ConceptRow = { slug: string; title: string; summary: string; names: string[]; stale: boolean };
export type Concept = { slug: string; title: string; summary?: string; names?: string[]; body: string; relations?: { how: string; slug: string; title: string }[]; linked_from?: { kind: 'note' | 'study'; slug: string; title: string }[] };
export type StudyList = { studies: Study[]; understanding: Understanding };
