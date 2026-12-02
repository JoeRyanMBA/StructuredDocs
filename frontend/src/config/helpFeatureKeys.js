/**
 * Central registry of all HelpIcon feature keys used in the app.
 *
 * HOW TO ADD A NEW HELP ICON:
 * 1. Add an entry here (key, label, location, hint).
 * 2. Drop <HelpIcon feature="your.key" /> into the relevant Vue template.
 * 3. Go to Admin → Help Links and toggle it on with a description.
 */

export const HELP_FEATURE_KEYS = [
  // ── Dashboards and account ───────────────────────────────────────────────
  {
    key: 'dashboard.home',
    label: 'Project Hub Dashboard',
    location: 'Project Hub dashboard (header)',
    hint: 'Overview of projects, pending work, recent activity, and quick actions.',
  },
  {
    key: 'author.dashboard',
    label: 'Author Dashboard',
    location: 'Author Dashboard (header)',
    hint: 'Writing progress and quick actions for creating and managing content.',
  },
  {
    key: 'author.history',
    label: 'Author History',
    location: 'Author History page (header)',
    hint: 'Reviewing the content changes made by the signed-in author.',
  },
  {
    key: 'profile.edit',
    label: 'Profile',
    location: 'Profile page (header)',
    hint: 'Updating the signed-in user profile and account details.',
  },

  // ── Authoring ────────────────────────────────────────────────────────────
  {
    key: 'topics.list',
    label: 'Topics',
    location: 'Topics list page (header)',
    hint: 'Overview of what topics are and how to create and organise them.',
  },
  {
    key: 'topics.create',
    label: 'Create Topic',
    location: 'Create Topic page (header)',
    hint: 'Explains topic fields: title, content, status, and collection membership.',
  },
  {
    key: 'topics.edit',
    label: 'Edit Topic',
    location: 'Edit Topic page (header)',
    hint: 'Tips for using the rich-text editor, inserting snippets, and saving.',
  },
  {
    key: 'topics.view',
    label: 'Topic Detail',
    location: 'Topic detail/view page (header)',
    hint: 'What users can do from the topic view: request reviews, publish, export.',
  },

  // ── Collections ──────────────────────────────────────────────────────────
  {
    key: 'collections.dashboard',
    label: 'Collections Dashboard',
    location: 'Collections Dashboard (header)',
    hint: 'How collections work: grouping topics, nesting, and hierarchy.',
  },
  {
    key: 'collections.organize',
    label: 'Organize Collection',
    location: 'Organize page (header)',
    hint: 'How to drag-and-drop topics to reorder them within a collection.',
  },
  {
    key: 'collections.create',
    label: 'Create Collection',
    location: 'Create Collection page (header)',
    hint: 'Creating a collection and choosing its parent and project.',
  },

  // ── Projects ─────────────────────────────────────────────────────────────
  {
    key: 'projects.list',
    label: 'Projects',
    location: 'Projects page (header)',
    hint: 'How projects work: grouping collections with tasks, milestones, and stakeholders.',
  },
  {
    key: 'projects.tasks',
    label: 'Tasks',
    location: 'Projects page — Tasks tab',
    hint: 'Creating and managing tasks, assigning them, and tracking completion.',
  },
  {
    key: 'projects.milestones',
    label: 'Milestones',
    location: 'Projects page — Milestones tab',
    hint: 'Setting milestone dates and linking tasks to track project progress.',
  },
  {
    key: 'projects.stakeholders',
    label: 'Stakeholders',
    location: 'Projects page — Stakeholders tab',
    hint: 'Adding stakeholders and their roles to a project.',
  },
  {
    key: 'projects.create',
    label: 'Create Project',
    location: 'Create Project page (header)',
    hint: 'Creating a project and setting its core details.',
  },
  {
    key: 'projects.timeline',
    label: 'Project Timeline',
    location: 'Project Timeline page (header)',
    hint: 'Reading the Gantt timeline and project work breakdown.',
  },

  // ── Import ───────────────────────────────────────────────────────────────
  {
    key: 'import.upload',
    label: 'Import Content',
    location: 'Import Content page (header)',
    hint: 'Explains the import tool and supported file types (.docx, .md).',
  },
  {
    key: 'import.dashboard',
    label: 'Import Dashboard',
    location: 'Import Dashboard (header)',
    hint: 'Tracking the status of in-progress and completed document imports.',
  },
  {
    key: 'import.review',
    label: 'Import Review',
    location: 'Import Review page (header)',
    hint: 'How to review staged import content before committing it as topics.',
  },
  {
    key: 'import.history',
    label: 'Import History',
    location: 'Import History page (header)',
    hint: 'Reviewing previous document imports and their outcomes.',
  },

  // ── Publishing ───────────────────────────────────────────────────────────
  {
    key: 'publish.dashboard',
    label: 'Publication Dashboard',
    location: 'Publication Dashboard (header)',
    hint: 'Overview of publications, exporting PDFs and mobile knowledge bases.',
  },
  {
    key: 'publish.pdf',
    label: 'Publish to PDF',
    location: 'Publish PDF page (header)',
    hint: 'Choosing format options and generating a PDF from your publication.',
  },
  {
    key: 'publish.mobile-kb',
    label: 'Publish Mobile KB',
    location: 'Publish Mobile KB page (header)',
    hint: 'Creating a self-contained HTML knowledge base for offline or mobile use.',
  },
  {
    key: 'publish.view',
    label: 'Publication Detail',
    location: 'Publication detail page (header)',
    hint: 'Browsing and managing the content in a specific publication.',
  },

  // ── Reviews ──────────────────────────────────────────────────────────────
  {
    key: 'reviews.dashboard',
    label: 'Reviews Dashboard',
    location: 'Reviews Dashboard (header)',
    hint: 'Overview of the review workflow: requesting reviews, tokens, and feedback.',
  },
  {
    key: 'reviews.request',
    label: 'Request Review',
    location: 'Request Review modal',
    hint: 'How to request a review from an internal reviewer or external SME.',
  },
  {
    key: 'reviews.feedback',
    label: 'Review Feedback',
    location: 'Review Feedback page (header)',
    hint: 'Reviewing inline feedback from SMEs and accepting or rejecting suggestions.',
  },
  {
    key: 'reviews.bulk',
    label: 'Bulk Review',
    location: 'Bulk Review Portal (header)',
    hint: 'Sending multiple topics for review in a single session.',
  },
  {
    key: 'reviews.history',
    label: 'Review History',
    location: 'Review History page (header)',
    hint: 'Searching and auditing past and in-progress reviews.',
  },
  {
    key: 'reviews.tasks',
    label: 'Review Tasks',
    location: 'Review Tasks page (header)',
    hint: 'Finding assigned review work and opening outstanding tasks.',
  },
  {
    key: 'reviews.sme',
    label: 'SME Reviews',
    location: 'SME Reviews page (header)',
    hint: 'Managing subject-matter expert reviews and review links.',
  },
  {
    key: 'reviews.incorporate',
    label: 'Incorporate Review Feedback',
    location: 'Incorporate Feedback page (header)',
    hint: 'Reviewing feedback and incorporating approved changes into content.',
  },

  // ── Snippets ─────────────────────────────────────────────────────────────
  {
    key: 'snippets.library',
    label: 'Snippets Library',
    location: 'Snippets Library page (header)',
    hint: 'Reusable content blocks that can be inserted into topics by audience tag.',
  },

  // ── Variables ────────────────────────────────────────────────────────────
  {
    key: 'variables.list',
    label: 'Variables',
    location: 'Admin Variables page (header)',
    hint: 'Publish-time variables that get substituted when a publication is exported.',
  },

  // ── Tags ─────────────────────────────────────────────────────────────────
  {
    key: 'tags.list',
    label: 'Tags',
    location: 'All Tags page (header)',
    hint: 'Using tags to categorise and filter topics, tasks, and other resources.',
  },

  // ── Links ─────────────────────────────────────────────────────────────────
  {
    key: 'links.list',
    label: 'Links',
    location: 'All Links page (header)',
    hint: 'Managing cross-topic links and checking for broken references.',
  },

  // ── Images ───────────────────────────────────────────────────────────────
  {
    key: 'images.list',
    label: 'Images',
    location: 'All Images page (header)',
    hint: 'Browsing and managing images uploaded or extracted during imports.',
  },

  // ── Admin ─────────────────────────────────────────────────────────────────
  {
    key: 'admin.dashboard',
    label: 'Admin Dashboard',
    location: 'Admin Dashboard (header)',
    hint: 'Overview of system health, user counts, and quick administrative actions.',
  },
  {
    key: 'admin.users',
    label: 'User Management',
    location: 'Admin — Manage Users page (header)',
    hint: 'Creating accounts, setting roles (author, reviewer, admin), and deactivating users.',
  },
  {
    key: 'admin.audit',
    label: 'Audit Log',
    location: 'Admin — Audit Log page (header)',
    hint: 'Immutable record of all create, update, and delete actions in the system.',
  },
  {
    key: 'admin.logs',
    label: 'System Logs',
    location: 'Admin — System Logs page (header)',
    hint: 'Filtering and investigating application and system log events.',
  },
  {
    key: 'admin.metrics',
    label: 'Performance Metrics',
    location: 'Admin — Performance Metrics page (header)',
    hint: 'Reviewing database, performance, user, and system-health metrics.',
  },
  {
    key: 'admin.feedback',
    label: 'Feedback',
    location: 'Admin — Feedback page (header)',
    hint: 'Reviewing, updating, and archiving user feedback submissions.',
  },
  {
    key: 'admin.bugs',
    label: 'Bug Reports',
    location: 'Admin — Bug Reports page (header)',
    hint: 'Reviewing, updating, and archiving bug reports submitted by users.',
  },
  {
    key: 'admin.help-links',
    label: 'Help Links',
    location: 'Admin — Help Links page (header)',
    hint: 'Configuring contextual descriptions and knowledge-base links for page help icons.',
  },
  {
    key: 'admin.find-replace',
    label: 'Find & Replace',
    location: 'Admin — Find & Replace page (header)',
    hint: 'Safely searching and replacing text across supported content fields, including with RegEx.',
  },
  {
    key: 'admin.archived-projects',
    label: 'Archived Projects',
    location: 'Admin — Archived Projects page (header)',
    hint: 'Reviewing and restoring archived projects.',
  },
  {
    key: 'admin.archived-collections',
    label: 'Archived Collections',
    location: 'Admin — Archived Collections page (header)',
    hint: 'Reviewing and restoring archived collections.',
  },
  {
    key: 'admin.archived-feedback',
    label: 'Archived Feedback',
    location: 'Admin — Archived Feedback page (header)',
    hint: 'Reviewing and restoring archived feedback submissions.',
  },
  {
    key: 'admin.archived-bugs',
    label: 'Archived Bug Reports',
    location: 'Admin — Archived Bug Reports page (header)',
    hint: 'Reviewing and restoring archived bug reports.',
  },
  {
    key: 'admin.notifications-create',
    label: 'Create Notification',
    location: 'Admin — Create Notification page (header)',
    hint: 'Composing and publishing a notification for selected dashboards or all users.',
  },
  {
    key: 'admin.notifications-manage',
    label: 'Manage Notifications',
    location: 'Admin — Notification Management page (header)',
    hint: 'Viewing, editing, and removing existing notifications.',
  },
  {
    key: 'admin.notifications-edit',
    label: 'Edit Notification',
    location: 'Admin — Edit Notification page (header)',
    hint: 'Updating the title, message, type, and status of a notification.',
  },
  {
    key: 'admin.export-branding',
    label: 'Export Branding',
    location: 'Admin — Export Branding Settings page (header)',
    hint: 'Configuring default logos, colors, cover images, and styles for exports.',
  },
]

/** Quick lookup: key → registry entry */
export const HELP_KEY_MAP = Object.fromEntries(
  HELP_FEATURE_KEYS.map(e => [e.key, e])
)
