// Portal text, kept apart from code so Arabic (right to left) can be added later (02 NFR-16).
export const t = {
  product: "Marsa",
  tagline: "Share AI-made apps safely, inside the Kingdom",
  nav: { mine: "My apps", shared: "Shared with me", create: "New app", gallery: "Prompt gallery", reviews: "Reviews", admin: "Admin", audit: "Audit log" },
  signOut: "Sign out",
  signingIn: "Signing you in…",
  loading: "Loading…",
  empty: { mine: "You have not published any apps yet.", shared: "No apps are shared with you yet." },
  rules: {
    title: "Platform rules",
    intro: "Read these once before your first upload.",
    items: [
      "Upload one .html file, or one .zip with index.html and its local files (CSS, JS, images, fonts, data). Server-side code does not run.",
      "Link your files with relative paths (style.css, not /style.css).",
      "Apps can call only outside hosts on the approved list, at fixed addresses, with no app data added. Other calls, and links or redirects to other sites, will not work here.",
      "Browser storage (localStorage) is saved to the platform's shared store automatically. IndexedDB, cookies and sign-in flows are not available.",
      "Every upload is scanned. If it holds personal data, a data owner reviews it before it goes live.",
      "Shape, not data: never paste real company data into an outside AI tool. Give it column names only; load the real file on the platform.",
      "Exported JSON files can carry personal data out of the platform: keep them inside approved locations.",
    ],
    accept: "I have read the rules",
  },
  form: {
    file: "App file (.html or .zip)", title: "Title", viewers: "Who can open it", editors: "Editors (can change shared data)",
    coowners: "Co-owners", expiry: "Expiry date (optional)", classification: "Data classification", purpose: "Processing purpose",
    personal: "Does the app hold personal data?", scope: "Browser storage", scopeShared: "Shared by all viewers",
    scopeViewer: "Private per viewer", writeRule: "Who can change shared data", writeAll: "All viewers",
    writeEditors: "Only named editors", publish: "Upload and publish", yes: "Yes", no: "No",
  },
  states: {
    scanning: "Scanning", invalid: "Not accepted", pending_review: "Waiting for data owner", approved: "Approved, publishing",
    rejected: "Rejected", published: "Published",
  } as Record<string, string>,
};
