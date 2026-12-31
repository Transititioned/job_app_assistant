const GRC_KEYWORD_GROUPS = { AML: ["AML", "AML/CTF", "anti-money laundering"], INVESTIGATIONS_MANAGER: ["fraud"] };
const GRC_OUT_KEYWORDS = ["sales", "graduate"];
const GRC_RESUME_BY_GROUP = { AML: "AML", INVESTIGATIONS_MANAGER: "Investigations Manager" };

function getFirstMatchedGrcGroup(text) {
  for (const groupName in GRC_KEYWORD_GROUPS) {
    if (hasAnyKeyword(text, GRC_KEYWORD_GROUPS[groupName])) {
      return groupName;
    }
  }
  return "";
}
