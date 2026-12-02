/**
 * Does a partial transcript end mid-thought? Used to wait longer before ending the utterance when
 * the speaker trails off on a filler ("um"), a conjunction ("and", "but") or a word that needs an
 * object ("curious on", "what about the"). Kate, 2026-12-01: "Um I'm curious on" was sent mid-thought.
 */

const FILLERS = ["um", "umm", "uh", "uhh", "er", "erm", "hmm", "mm", "ah", "like", "so", "well", "okay so"];

const DANGLING = [
  // conjunctions
  "and", "but", "or", "because", "cause", "since", "although", "though", "if", "whether", "then",
  // prepositions
  "on", "about", "of", "to", "for", "with", "in", "into", "from", "at", "by", "between", "than", "like",
  "regarding", "around", "versus", "vs",
  // determiners and words that start a phrase
  "the", "a", "an", "this", "that", "these", "those", "my", "your", "their", "its", "his", "her", "our",
  "some", "any", "which", "what", "how", "why", "who", "whose", "where", "when",
  // auxiliaries / openings left hanging
  "is", "are", "was", "were", "do", "does", "did", "can", "could", "would", "should", "will", "i", "i'm",
  "it's", "there's", "you", "we", "they", "more", "less", "also", "just", "maybe", "kind of", "sort of",
  "tell me", "i mean", "you know", "curious", "wondering", "thinking",
];

/** Complete phrases that happen to end on a dangling word. */
const COMPLETE = ["go on", "carry on", "move on", "keep going on", "hold on", "come on", "turn it on", "and so on", "what's going on", "is going on"];

const PHRASES = [...FILLERS, ...DANGLING].sort((a, b) => b.length - a.length);

export function trailsOff(text: string): boolean {
  const t = text
    .toLowerCase()
    .replace(/[’]/g, "'")
    .replace(/[^a-z' ]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  if (!t) return false;
  if (COMPLETE.some((p) => t === p || t.endsWith(` ${p}`))) return false;
  return PHRASES.some((p) => t === p || t.endsWith(` ${p}`));
}
