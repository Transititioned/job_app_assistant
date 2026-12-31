/** Test copy with a short, fictional table. The functions match JobAlerter's so the fingerprint check is exercised. */
const JOB_RULES = [
  { family: "AI", any: ["ai", 'genai', "digital transformation"], score: 80, priority: 1, resume: "Morgan Tester - AI" }, // whole words
  { family: "RISK", target: true, any: ["risk", "cps 230"], score: 90, priority: 1, resume: "Risk Example.docx", },
  {
    family: "ERP_PM", target: true, /* both lists must match */
    all: [["erp", "sap"], ["project manager", "pm"]],
    score: 80, priority: 1, resume: "Morgan Tester - ERP.docx"
  },
  { family: "CHANGE", any: ["change manager"], not: ["climate"], score: 75, priority: 2, resume: "Change Example.docx" }
];

const DEFAULT_JOB_RULE = { family: "DEFAULT", score: 20, priority: 3, resume: "Morgan Tester - ERP.docx" };

function getJobMetadata(title) {
  const rule = JOB_RULES.find(r => matchesJobRule_(title, r)) || DEFAULT_JOB_RULE;
  return { score: rule.score, resume: rule.resume, priority: rule.priority, family: rule.family };
}

/** True for the targeted role families, unless the title is junior, sales, clinical etc. */
function isTargetRole(title) {
  return JOB_RULES.some(r => r.target && matchesJobRule_(title, r)) &&
    !hasAnyKeyword(title, GRC_OUT_KEYWORDS);
}

function matchesJobRule_(title, rule) {
  if (rule.not && hasAnyKeyword(title, rule.not)) return false;
  if (rule.all) return rule.all.every(list => hasAnyKeyword(title, list));
  return hasAnyKeyword(title, rule.any);
}

/**
 * Whole-word match: "ai" matches "AI Lead" and "AI/ML" but not "Retail".
 * Allows a plural "s", and treats spaces and hyphens alike.
 */
function hasAnyKeyword(text, keywords) {
  const cleanText = String(text || "").toLowerCase();
  return keywords.some(keyword => {
    const pattern = String(keyword).toLowerCase()
      .replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
      .replace(/[\s-]+/g, "[\\s-]+");
    return new RegExp("(^|[^a-z0-9])" + pattern + "s?($|[^a-z0-9])").test(cleanText);
  });
}
