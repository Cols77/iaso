/** SR-633: a Comment button after each section title and each diagram the owner may comment on.
 *  The labels are the server's (`parts`), so a heading the page adds around the design has none. */
export function placeComments(root: HTMLElement, parts: string[], pick: (part: string) => void): void {
  root.querySelectorAll('.comment-here').forEach((old) => old.remove());
  let title = ''; let drawn = 0;
  for (const node of root.querySelectorAll<HTMLElement>('h2, figure.study-diagram, pre > code.language-mermaid')) {
    const heading = node.tagName === 'H2';
    if (heading) { title = node.textContent?.trim() ?? ''; drawn = 0; } else drawn += 1;
    const label = heading ? title : `Diagram ${drawn} in ${title}`;
    if (!parts.includes(label)) continue;
    const button = document.createElement('button');
    button.type = 'button'; button.className = 'comment-here'; button.textContent = 'Comment';
    button.setAttribute('aria-label', `Comment on ${label}`);
    button.onclick = () => pick(label);
    (node.tagName === 'CODE' ? node.parentElement! : node).after(button);
  }
}
