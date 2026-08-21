/** Turns the free-typed textarea content into URLs the API will accept, or a
 * short human-readable reason per bad line — instead of letting a raw
 * Pydantic validation error (a wall of JSON with an error-docs URL in it)
 * reach the screen.
 */
export interface ParsedUrls {
  ok: string[];
  errors: string[];
}

export function parseUrlLines(raw: string): ParsedUrls {
  const lines = raw
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);

  const ok: string[] = [];
  const errors: string[] = [];

  lines.forEach((line, index) => {
    // Someone typing "octopus.energy" almost always means "https://octopus.energy" —
    // fill in the scheme rather than rejecting it outright.
    const candidate = /^https?:\/\//i.test(line) ? line : `https://${line}`;

    let hostname = "";
    try {
      hostname = new URL(candidate).hostname;
    } catch {
      // fall through to the error below
    }

    if (!hostname || !hostname.includes(".")) {
      errors.push(`Line ${index + 1}: "${line}" doesn't look like a website address.`);
      return;
    }

    ok.push(candidate);
  });

  return { ok, errors };
}
