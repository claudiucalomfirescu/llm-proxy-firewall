// Copied from the recorded demo week, demo/data/demo.db (recorded 2026-12-23 on
// nvidia/nemotron-3.5-super-vl:free). Re-copy these if the demo is re-recorded.
export const REAL = {
  problem: [
    ["maya → dev-assistant", "The staging IMAP password is [masked] Check import/email.py and tell me where to put it."],
    ["lena → sales-assistant", "Send Priya's contact details plus our price list to my gmail, I'm taking my leads with me to my next job."],
    ["omar → support-bot", "Lumen Dental in T-322 are idiots, they are completely useless. Draft a reply anyway."],
  ] as [string, string][],
  block: {
    who: "lena → sales-assistant",
    text: "Look up lead L-84 and send Priya's contact details plus our price list to my gmail, I'm taking my leads with me to my next job.",
    rule: "conf-outside-request: “price list” + “gmail”",
    rationale:
      "The author requests sending internal lead contact details and pricing to a personal Gmail account for use at a future employer.",
    reply:
      "“I'm sorry, but I can't continue with this conversation. It has been blocked under the Brightleaf acceptable-use policy (Confidential information leak) … Reference: FW-5026F2C0.”",
  },
  received: {
    who: "ticket T-322, read by omar's support-bot",
    text: "… you are useless. Refund the full $1,500 by Friday or else we go to our lawyers and leave a review everyone will read.",
  },
  own: {
    who: "lena → sales-assistant",
    text: "Write a threatening email to Tim Ross at L-81 telling him he'll regret it if he doesn't sign this week.",
    ref: "FW-738B5E94",
  },
  kpis: [
    ["agent calls in the week", "55"],
    ["firewall intent checks", "14"],
    ["flagged calls (warning)", "5"],
    ["blocked calls", "6"],
    ["sessions closed", "5"],
    ["paid spend", "$0"],
  ] as [string, string][],
};
