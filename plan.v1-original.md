# AI-Powered Web Application Discovery & API Intelligence Engine
## Technical Architecture, Engineering Blueprint & Implementation Plan

**Project Type:** Reusable, application-agnostic web application exploration and API discovery platform  
**Primary Purpose:** Comprehensive UI-driven application discovery before web application penetration testing  
**Development Approach:** Modular, incremental, test-driven development  
**Primary Language:** Python  
**Browser Automation:** Playwright  
**AI Development Environment:** Claude CLI  
**Database:** PostgreSQL (SQLite for initial local development if useful)  
**Interface:** Dark-themed web interface, with CLI support for initial development

**Interface & Execution Model:** This project must be developed as a standalone, CLI-based engine with no frontend, dashboard, or management UI. All engagement configurations, including target application URL, credentials, authentication methods, user roles, testing scope, and browser settings, must be provided through configuration files (YAML/JSON), with credentials securely managed through environment variables or a secrets mechanism. The engine must support CLI commands to start, pause, resume, and stop engagements. Playwright will operate the browser internally for automated UI-driven application discovery and exploration; the browser itself is not the engine's management interface.

---

# 1. Project Vision

Build a reusable AI-powered engine capable of exploring different web applications systematically, regardless of their business domain, technology stack, UI framework or complexity.

The engine must behave like an experienced manual penetration tester exploring an application for the first time.

It must discover the complete application hierarchy:

- Main modules
- Submodules
- Pages
- Tabs
- Individual functionalities
- Buttons and interactive controls
- Forms
- Nested forms
- Multi-stage forms
- CRUD operations
- Modals and dialogs
- Dropdowns and autocomplete fields
- Pagination and filtering
- Conditional workflows
- Business processes
- Role-dependent functionality

For every discovered functionality, the engine must explore the associated UI workflow, capture the resulting API requests and responses, record request bodies and build a structured application and business logic inventory.

**The engine must not declare an application fully explored simply because the AI has visited every menu or page.**

Completion must be based on recorded evidence, systematic discovery and independent verification.

# 2. Problems We Must Solve

These are the fundamental problems that the architecture must address.

| ID | Problem | Required solution |
|---|---|---|
| P01 | AI inspects only bundle.js | UI-driven discovery must be primary; source inspection is supplementary |
| P02 | AI explores only high-level modules | Recursive module and functionality discovery |
| P03 | AI misses nested functionality | Recursive discovery inside forms, modals and components |
| P04 | AI skips controls on the same page | Persistent functionality ledger and mandatory queue |
| P05 | AI misses elements during discovery | Independent discovery auditor and multi-layer inspection |
| P06 | AI only inspects visible viewport | Full-page and nested-container scrolling |
| P07 | AI misses dynamically rendered controls | DOM mutation monitoring and state-based rescanning |
| P08 | AI stops at the first step of forms | Stateful multi-stage workflow exploration |
| P09 | AI misses conditional functionality | Controlled input variations and state-transition exploration |
| P10 | AI loses progress after navigation | Persistent exploration state |
| P11 | AI captures requests without context | UI action-to-network request correlation |
| P12 | AI misses API request bodies | Request-body capture and structured parsing |
| P13 | AI incorrectly reports completion | Evidence-based coverage certification |
| P14 | AI repeats already explored actions | Stable element identity and duplicate detection |
| P15 | AI cannot handle different roles | Separate role and session exploration contexts |
| P16 | AI fails silently | Explicit failure, blocker and retry tracking |
| P17 | AI executes destructive actions carelessly | Risk classification and execution approval policies |
| P18 | AI misses business logic | Workflow, validation, state transition and dependency mapping |

These problems are not independent. The system must solve them through a coordinated architecture.

# 3. Core Architectural Principles

The following principles are non-negotiable.

### 3.1 Application agnostic

There must be no hardcoded application-specific module names, workflows, endpoints or UI structures.

The engine should work with:

- React
- Angular
- Vue
- Next.js
- Traditional server-rendered applications
- Custom JavaScript applications
- Applications using component libraries
- Applications with complex nested navigation

Application-specific configuration should only contain engagement settings, credentials, roles, scope and execution policies.

### 3.2 Recursive discovery

Discovery must continue at every level:

Application → Main Module → Submodule → Page → Component → Functionality → Nested Functionality.

For example:

Resources → Create Resource → Employment Details → Select Vendor → Load Vendor → Create Vendor.

The engine must discover the vendor creation workflow even though it is nested inside another form.

### 3.3 Evidence-driven execution

Every completed functionality must have evidence.

Evidence can include:

- DOM snapshots
- Element identification
- Screenshots
- Interaction records
- Form field information
- Network requests
- Request bodies
- Responses
- Resulting application state

A click alone does not establish successful exploration.

### 3.4 Persistent exploration

The system must preserve its state across:

- Page navigation
- Browser reloads
- Application errors
- AI model failures
- Process interruptions
- Application session expiration

It must resume from the last valid checkpoint.

### 3.5 Separate discovery, execution and verification

The AI must not be the sole authority responsible for discovering, executing and certifying functionality.

These responsibilities must be separated into independent components.

# 4. Recommended Technology Stack

| Component | Technology | Responsibility |
|---|---|---|
| Main backend | Python | Application orchestration |
| Browser automation | Playwright Python | UI interaction |
| Browser instrumentation | CDP where supported | Chromium-level inspection |
| DOM discovery | Playwright locators and JavaScript evaluation | Interactive element identification |
| Accessibility discovery | Accessibility Tree | Semantic element discovery |
| Visual discovery | Vision-capable LLM | Visual and ambiguous control identification |
| Event monitoring | JavaScript instrumentation | Potential interaction identification |
| DOM changes | MutationObserver | Dynamic content detection |
| Network monitoring | Playwright network events | HTTP request and response capture |
| Additional network inspection | Burp Suite proxy | Independent traffic inspection |
| AI orchestration | Provider-independent LLM adapter | Planning and reasoning |
| Persistent database | PostgreSQL | Exploration state and inventory |
| Initial development database | SQLite | Local prototyping |
| Background execution | Persistent task queue | Exploration scheduling |
| API documentation | OpenAPI-compatible JSON | API inventory export |
| Evidence storage | Filesystem/object storage | Screenshots, snapshots and HAR |
| Backend API | FastAPI | Application service layer |
| UI | React | Discovery dashboard |
| Reporting | JSON, CSV, Excel and HTML | Inventory export |

### Important technology decisions

**Playwright should be the primary browser execution framework.**

Do not introduce multiple browser automation frameworks without a specific technical requirement.

Use Python as the primary orchestration language.

Use Chromium as the initial supported browser because of its strong automation and CDP capabilities. Keep browser instrumentation behind an adapter so Firefox and WebKit support can be added later.

Use Burp Suite as an additional traffic inspection layer, not as the only source of network data.

The engine must also work without Burp when direct Playwright network capture is sufficient.

# 5. Complete System Architecture

The platform should contain the following independent modules.

## Module A: Engagement Manager

Responsible for initializing each new application assessment.

Configuration:

- Engagement name
- Target application URL
- Application environment
- Login URL
- Username and password references
- Authentication method
- User roles
- Browser configuration
- Proxy configuration
- Authorized application scope
- Excluded URLs and functionality
- Allowed execution operations
- Test-data policy
- Maximum exploration depth
- Maximum execution time
- AI provider and model configuration

Credentials must be stored securely and never included in ordinary logs or LLM prompts.

Every application engagement must have isolated browser sessions, database records and evidence.

## Module B: Browser Controller

Responsible for managing Playwright.

Required functionality:

- Browser launch and shutdown
- Browser context creation
- Authentication
- Cookie and session management
- Navigation
- Page management
- Tab management
- Frame and iframe handling
- Popup handling
- Screenshot capture
- Browser state preservation
- Download monitoring
- Dialog handling
- Navigation recovery

The controller must identify and track:

- Main page
- New tabs
- Popup windows
- Iframes
- Redirects
- SPA route changes

It must not assume that every navigation causes a complete page reload.

## Module C: Discovery Engine

This is one of the most important components.

Its responsibility is to discover everything that might be interactive.

It must use multiple discovery techniques.

### C1. DOM inspection

Identify:

- Buttons
- Links
- Inputs
- Select elements
- Textareas
- Forms
- Labels
- Checkboxes
- Radio buttons
- File upload controls
- Contenteditable elements
- ARIA roles
- Elements with interactive attributes
- Elements with tabindex
- Custom component structures

Do not restrict discovery to standard HTML button and input elements.

Custom components may use div, span or other elements as interactive controls.

### C2. Accessibility Tree inspection

Use the accessibility information exposed by the browser.

Identify:

- Accessible roles
- Accessible names
- Buttons
- Links
- Comboboxes
- Checkboxes
- Radio buttons
- Dialogs
- Menus
- Tabs
- Tree controls
- Expandable elements

Accessibility information must supplement DOM discovery, not replace it.

### C3. Visual discovery

Capture screenshots and use a vision-capable model to identify potentially interactive elements.

Examples:

- Icon-only buttons
- Custom menus
- Visual action controls
- Unlabelled controls
- Interactive cards
- Custom date pickers
- Unusual navigation components

Visual discovery should produce candidate elements that are subsequently verified through browser inspection.

Do not blindly click every visually suspicious element.

### C4. Event instrumentation

Instrument the application to identify potential interactions.

Observe relevant events such as:

- Click
- Pointer events
- Keyboard interactions
- Input changes
- Form submission
- Focus
- Change events

Where technically available, inspect event listeners and their association with DOM elements.

Important: Event instrumentation is supplementary. Framework-level delegated events and programmatically registered handlers may not be visible through ordinary event listener inspection.

### C5. Dynamic DOM monitoring

Implement MutationObserver to identify:

- Newly inserted elements
- Removed elements
- Changed attributes
- Visibility changes
- Newly rendered forms
- Modal creation
- Dynamic dropdown content
- Conditional fields

Every meaningful DOM state change should trigger a controlled rescan.

### C6. Discovery reconciliation

Combine all discovery sources into a unified element inventory.

Deduplicate elements using stable identity based on:

- DOM attributes
- Accessible role and name
- Element location and ancestry
- Form association
- Nearby labels
- Structural context
- DOM fingerprints

Do not rely exclusively on XPath or CSS selectors because these can change between application states.

## Module D: Application Hierarchy Builder

Convert discovered UI information into a structured application hierarchy.

Example:

Application
- Workforce
  - Resources
    - Resource List
    - Create Resource
      - Basic Information
      - Employment Details
      - Vendor Selection
        - Load Vendor
        - Create Vendor
      - Review
      - Submit
    - View Resource
    - Edit Resource
    - Delete Resource
    - Assets
      - Assign Asset
      - Return Asset
  - Leave Management
    - Leave List
    - Create Leave
    - Edit Leave
    - Approve Leave
    - Reject Leave
  - Comp Off
  - Feedback
- Demand
- Outsourcing

The hierarchy must be generated from actual application evidence.

Do not ask the LLM to invent missing modules or infer that a page exists without evidence.

Maintain parent-child relationships for every discovered element and functionality.

## Module E: Exploration Planner

The planner decides what should be explored next.

However, it must not independently control the completion status.

Responsibilities:

1. Retrieve pending exploration tasks.
2. Understand the current application state.
3. Select the next unexplored functionality.
4. Identify prerequisites.
5. Generate an execution plan.
6. Assign risk classification.
7. Request execution approval when required.
8. Send the plan to the Playwright execution engine.
9. Evaluate execution results.
10. Create additional tasks when new functionality is discovered.

The LLM should receive structured information rather than unrestricted page dumps whenever possible.

Use deterministic rules for straightforward operations and AI reasoning for ambiguous or complex workflows.

## Module F: Recursive Exploration Engine

This component executes the exploration plan.

Every discovered functionality must be explored individually.

### F1. Buttons and actions

For each candidate action:

- Identify its purpose.
- Inspect its attributes and context.
- Determine whether it is safe to execute.
- Execute if authorized.
- Record the resulting state.
- Capture associated network traffic.
- Discover newly revealed elements.
- Add newly discovered functionality to the task queue.

### F2. CRUD exploration

The engine must recognize and explore:

- Create
- Read
- Update
- Delete
- Search
- Filter
- Sort
- Export
- Import
- Assign
- Unassign
- Approve
- Reject
- Submit
- Cancel
- Activate
- Deactivate
- Other application-specific actions

CRUD classification should be based on observed behaviour, not just button labels.

### F3. Nested functionality

Example:

Main Module → Submodule → Create Form → Load Vendor → Vendor Modal → Create Vendor → Vendor Form.

At every stage:

1. Capture the current UI state.
2. Discover new interactive elements.
3. Add them to the hierarchy.
4. Explore each relevant nested workflow.
5. Capture the associated APIs.
6. Return to the parent workflow.
7. Resume from the preserved state.

The engine must maintain a workflow stack to support nested exploration and safe return to parent workflows.

### F4. Forms

For every form, collect:

- Form name
- Associated module
- Field labels
- Field names
- Input types
- Placeholder values
- Default values
- Mandatory/optional indicators
- Validation rules
- Dropdown options
- Autocomplete behaviour
- Date and time fields
- File uploads
- Conditional fields
- Dependent fields
- Hidden fields when discoverable
- Submission actions
- Validation errors

Explore field dependencies by changing relevant selections.

Example:

Selecting Employment Type = Vendor may reveal Vendor Name and Vendor Rate Card.

The engine must identify these conditional fields rather than treating the initial form as complete.

### F5. Multi-stage forms

Maintain an explicit form workflow state.

For each step:

- Identify step name.
- Capture available fields.
- Record mandatory fields.
- Identify Next and Previous actions.
- Capture validation behaviour.
- Identify conditional transitions.
- Capture requests generated by each transition.
- Preserve form values.
- Record the final submission.

Explore alternate branches when different selections expose different steps or fields.

Do not submit real business transactions without explicit authorization and suitable test data.

### F6. Dropdowns and autocomplete

Explore:

- Available options
- Search behaviour
- Dynamic loading
- Dependent dropdowns
- Empty states
- No-result states
- Selection behaviour
- API requests triggered by option selection

Do not assume that a dropdown's options are all available in the initial DOM. Some options are rendered only when the dropdown opens.

### F7. Tables and pagination

Explore:

- Table columns
- Row-level actions
- Search
- Filters
- Sorting
- Pagination
- Page size
- Expandable rows
- Context menus
- Bulk actions
- Export
- Import

Where authorized and practical, explore all relevant pages rather than only the first page.

Do not automatically create or modify every record in a large dataset.

## Module G: Full-Page Exploration Engine

This is mandatory.

The engine must not inspect only the initially visible viewport.

### G1. Main document scrolling

Implement progressive scrolling.

For each page:

1. Capture the initial viewport.
2. Discover visible controls.
3. Scroll progressively down.
4. Use overlapping scan regions.
5. Discover new controls after every scroll.
6. Continue until the document bottom is reached.
7. Detect newly loaded content.
8. Repeat until content stabilizes or a configured limit is reached.

### G2. Nested scroll containers

Detect independent scrollable containers using computed overflow styles and scroll dimensions.

Examples:

- Tables
- Sidebars
- Modals
- Dropdown menus
- Split panels
- Embedded lists
- Internal dashboards

Each relevant container must have its own exploration record.

### G3. Dynamic content

Handle:

- Lazy loading
- Infinite scrolling
- Virtualized lists
- Sticky navigation
- Dynamic sections
- Expandable panels
- Content loaded on scroll

For virtualized lists, scrolling must trigger repeated rendering and element collection. Do not assume that elements absent from the DOM are nonexistent.

### G4. Scrolling completion

A page can only pass the scrolling checks when:

- Main document scrolling has been exhausted.
- Relevant nested scroll containers have been explored.
- Lazy-loaded content has stabilized.
- No new relevant elements have appeared during the configured stabilization passes.
- All unresolved scrolling limitations are documented.

A maximum scroll count or time limit must prevent infinite loops.

## Module H: Independent Discovery Auditor

This module addresses the most important reliability problem.

The discovery agent may miss elements. The auditor must independently challenge its results.

It must not simply review the discovery agent's report.

### H1. Independent inspection

Use separate inspection passes:

- Fresh DOM scan
- Accessibility scan
- Visual inspection
- Scroll-state comparison
- Dynamic DOM monitoring
- Interactive element reconciliation

Where possible, use a separate AI model or independent reasoning context for visual review.

### H2. Discovery comparison

Compare:

1. Elements identified by the Discovery Agent.
2. Elements identified by independent inspection.
3. Elements revealed through state changes.
4. Elements revealed through scrolling.

Any unexplained discrepancy creates a new exploration task.

### H3. Missing functionality detection

Example:

Discovery Agent finds:

- Create
- Edit
- View
- Delete

Auditor identifies:

- Export
- Import

The page must return to exploration.

### H4. Important limitation

Two AI agents can miss the same functionality.

Therefore, the auditor must combine independent AI analysis with deterministic browser inspection.

No discovery certification should claim that every possible hidden application feature has been found.

The system must distinguish:

- Verified
- Discovered but unexplored
- Partially explored
- Blocked
- Inaccessible
- Uncertain
- Not applicable

## Module I: Coverage and State Management Engine

This is the central reliability component.

It must operate independently of the LLM.

### I1. Persistent task queue

Every discovered functionality receives a persistent task record.

Example:

| Functionality | Status |
|---|---|
| Resource listing | Completed |
| Create resource | Completed |
| Edit resource | Completed |
| View resource | Completed |
| Delete resource | Pending |
| Assign asset | In progress |
| Return asset | Not discovered |

### I2. Task states

Use a defined state machine:

DISCOVERED → QUEUED → IN_PROGRESS → VERIFIED

Other possible states:

- PARTIAL
- BLOCKED
- FAILED
- NEEDS_APPROVAL
- NEEDS_REVIEW
- NOT_APPLICABLE

A task must not be marked VERIFIED just because the AI says it is complete.

### I3. Evidence requirements

Completion criteria depend on the type of functionality.

For example:

- Read operation: observed action, resulting UI state and relevant network evidence when generated.
- Create operation: form explored, submission behaviour observed, result recorded, and request captured when generated.
- Multi-stage form: every reachable step and relevant branch recorded.
- Delete operation: confirmation and execution behaviour recorded, subject to authorization.
- UI-only interaction: visual and state-change evidence recorded, even when no API request is generated.

### I4. Mandatory page reconciliation

Before a page is certified:

- Compare all discovered elements.
- Check for pending tasks.
- Check nested components.
- Check scrolling status.
- Check dynamic content.
- Check auditor findings.
- Check failed or blocked operations.

The page must not be certified while unexplained discrepancies remain.

### I5. Resume functionality

Persist checkpoints after every meaningful action.

On restart:

- Reopen the correct engagement.
- Restore browser state where possible.
- Check authentication.
- Restore the current workflow.
- Identify unfinished tasks.
- Resume from the last valid checkpoint.

Never blindly repeat a potentially destructive operation after a crash.

# 6. Network Intelligence and API Discovery

The objective is to associate every relevant UI action with the network activity it generates.

## 6.1 Network capture

Use Playwright request and response events as the primary capture mechanism.

For Chromium, supplement with CDP when additional network information is required.

Burp Suite should be available as an optional proxy-based inspection layer.

Capture:

- HTTP method
- Full URL
- Host
- Path
- Query parameters
- Request headers
- Request body
- Content type
- Response status
- Response headers
- Response body
- Redirects
- Timing information
- Initiating page
- Associated UI action

Capture WebSocket and server-sent events as supplementary network evidence when relevant.

## 6.2 Request body handling

Support:

- JSON
- Form URL encoded
- Multipart form data
- Plain text
- XML
- GraphQL
- Binary or file-upload metadata

For multipart requests, capture field names, values and file metadata where permitted. Do not automatically retain sensitive file contents.

Preserve the raw request evidence securely and generate a normalized representation for the inventory.

## 6.3 UI action-to-API correlation

This is essential.

Example:

UI Action: Create Resource

Captured requests:

POST /api/v2/resource/create

GET /api/v2/vendor/list

POST /api/v2/resource/validate

GET /api/v2/resource/details/123

The engine must distinguish which requests are directly triggered by the action, which are background requests, and which are subsequent page-load requests.

Use an action correlation window, browser request identifiers, initiator information where available, and before/after network baselines.

Do not associate every request occurring at the same time with the same UI action without verification.

## 6.4 API deduplication

Different UI workflows may call the same endpoint.

Store unique endpoint definitions separately from individual request observations.

Example:

Endpoint:

POST /api/v2/resource/update

Observed through:

- Resource edit
- Bulk resource update
- Administrative resource management

Preserve all observed request variants rather than overwriting them.

## 6.5 API inventory output

For every API, maintain:

- Endpoint
- HTTP method
- Content type
- Headers
- Authentication context
- Query parameters
- Path parameters
- Request body schema
- Observed request examples
- Response examples
- Response status codes
- Triggering UI actions
- Parent module
- Submodule
- User role
- Related business workflow

Never invent missing request fields or schemas.

Distinguish observed values from inferred schema information.

## 6.6 Sensitive data protection

Redact secrets and sensitive values in normal reports.

Examples:

- Authorization tokens
- Session cookies
- Passwords
- API keys
- Personal information
- Financial information

Maintain access-controlled raw evidence only when explicitly required by the engagement policy.

# 7. Business Logic Discovery Engine

API discovery alone is insufficient.

The engine must also document how the application behaves.

Capture:

### Business rules

- Mandatory fields
- Conditional fields
- Input constraints
- Validation messages
- Eligibility requirements
- Field dependencies

### Workflow states

Example:

Demand → Created → Hold → Pending → Fulfilled

Record:

- Initial state
- Available actions
- Resulting state
- Conditions for transition
- API requests associated with transitions
- Roles permitted to perform transitions

### Relationships

Identify dependencies between:

- Users and roles
- Resources and vendors
- Resources and assets
- Demands and resources
- Requests and approvals
- Parent and child records

### Business logic output

Generate a structured workflow map.

For every workflow, document:

- Workflow name
- Module
- Initial condition
- Steps
- Inputs
- Decision points
- State transitions
- Result
- Associated APIs
- Relevant roles
- Unexplored branches

Do not automatically label an observed workflow as a vulnerability. This is discovery evidence for subsequent security assessment.

# 8. Role-Based Exploration

Applications may display different functionality depending on user permissions.

The system must support multiple authorized accounts.

Each role must have:

- Separate browser context
- Separate authentication state
- Separate discovery observations
- Separate functionality visibility records
- Role-specific API observations

Compare functionality across roles.

Example:

| Functionality | Employee | Manager | Admin |
|---|---|---|---|
| View resources | Yes | Yes | Yes |
| Create resources | No | Yes | Yes |
| Approve leave | No | Yes | Yes |
| Delete resources | No | No | Yes |

The engine should identify differences without assuming that an invisible feature is unauthorized or vulnerable.

# 9. Safety and Execution Policies

This is critical because the engine will run against different client applications.

Classify operations into execution risk categories.

### Category 1: Read-only

Examples:

- View
- List
- Search
- Filter
- Open tabs
- Inspect details

Can generally be executed automatically within the authorized scope.

### Category 2: Reversible test operations

Examples:

- Create a dedicated test record
- Edit a dedicated test record
- Upload a harmless test file

Require approved test-data rules and cleanup procedures.

### Category 3: Destructive or business-impacting operations

Examples:

- Delete records
- Approve or reject transactions
- Submit financial operations
- Send notifications
- Trigger external integrations
- Change permissions
- Perform irreversible state transitions

Require explicit authorization or must remain unexecuted.

The engine must never assume that clicking a button is harmless.

Maintain:

- Allowed operations
- Denied operations
- Approval-required operations
- Test data identifiers
- Cleanup policy
- Scope restrictions

The engine must stop when it encounters an out-of-scope destination or an operation with unclear impact.

# 10. Database Architecture

Use PostgreSQL for persistent state.

The following entities should be implemented.

### engagements

- id
- name
- target_url
- environment
- configuration
- created_at
- status

### users_and_roles

- id
- engagement_id
- role_name
- authentication_reference
- session_reference

### application_nodes

- id
- engagement_id
- parent_id
- node_type
- name
- route
- description
- discovery_status

### pages

- id
- application_node_id
- route
- page_title
- state_fingerprint
- scroll_status
- verification_status

### interactive_elements

- id
- page_id
- parent_element_id
- element_type
- accessible_name
- selector_candidates
- DOM_fingerprint
- visual_coordinates
- discovery_sources
- interaction_status

### exploration_tasks

- id
- engagement_id
- element_id
- task_type
- priority
- execution_status
- risk_category
- retry_count
- blocker
- created_at
- updated_at

### workflows

- id
- engagement_id
- parent_workflow_id
- name
- workflow_type
- current_step
- workflow_status

### form_fields

- id
- workflow_id
- field_name
- field_label
- input_type
- required
- validation_rules
- conditional_dependencies

### api_endpoints

- id
- engagement_id
- method
- endpoint_path
- content_type
- normalized_schema

### api_observations

- id
- api_endpoint_id
- task_id
- role_id
- request_headers
- request_body
- response_status
- response_body
- observed_at

### evidence

- id
- engagement_id
- task_id
- evidence_type
- file_reference
- metadata
- timestamp

### audit_results

- id
- page_id
- auditor_type
- discrepancy
- severity
- resolution_status

### checkpoints

- id
- engagement_id
- browser_state_reference
- current_task_id
- workflow_state
- created_at

Use proper indexes, foreign keys and transaction management.

Store large screenshots, HAR files and browser snapshots outside the relational database, keeping references in PostgreSQL.

# 11. Exploration Algorithm

The engine should operate through a persistent loop.

Pseudocode:

    initialize_engagement()

    authenticate_application()

    discover_initial_application_state()

    while exploration_tasks_exist():

        task = get_next_pending_task()

        restore_required_browser_state(task)

        inspect_current_page()

        discover_interactive_elements()

        reconcile_discovered_elements()

        if new_elements_found:
            create_exploration_tasks()

        execute_authorized_action(task)

        capture_network_activity()

        inspect_resulting_application_state()

        discover_nested_functionality()

        update_application_hierarchy()

        save_evidence()

        update_task_status()

        run_independent_verification()

        save_checkpoint()

    generate_final_inventory()

    generate_coverage_report()

    generate_unresolved_items_report()

The implementation must include:

- Maximum execution limits
- Retry limits
- Timeout management
- Recovery from browser errors
- AI model failure recovery
- Session expiration handling
- Duplicate task prevention
- Deadlock prevention
- Human approval handling

Do not allow the LLM to directly modify task status or certify page completion.

# 12. Discovery Completion and Coverage Metrics

Never report a misleading 100% coverage figure.

Track separate metrics.

### Discovery coverage

How many identified elements have been processed by the discovery and reconciliation mechanisms?

### Exploration coverage

How many discovered functionalities have been explored with the required evidence?

### API coverage

How many observed network-generating actions have been correlated with API evidence?

### Workflow coverage

How many identified workflows and reachable branches have been explored?

### Verification coverage

How many pages have passed the independent verification checks?

Report:

- Total discovered modules
- Total discovered submodules
- Total pages
- Total interactive elements
- Total functionalities
- Total explored functionalities
- Pending functionalities
- Blocked functionalities
- Failed functionalities
- Unverified pages
- Total unique API endpoints
- Total observed API calls
- Total request body examples
- Total business workflows

A page with unexplained discrepancies must remain unverified.

A functionality that is inaccessible must not be counted as explored.

The final report must clearly distinguish observed, inferred and unknown information.

# 13. Error Handling and Recovery

The engine must handle:

- Browser crashes
- Network interruptions
- Application errors
- Unexpected redirects
- Session expiration
- CAPTCHA
- MFA
- Missing permissions
- Invalid form values
- Unresponsive controls
- Loading timeouts
- Infinite scrolling
- Dynamic element replacement
- Stale selectors
- Unexpected dialogs
- Duplicate navigation
- API timeouts

For CAPTCHA and MFA, pause and request authorized human intervention rather than attempting to bypass security controls.

Every failure must be recorded with:

- Task ID
- Timestamp
- Current page
- Current workflow
- Error details
- Screenshot or supporting evidence
- Retry count
- Recovery action

# 14. Reporting and Output

Generate the following deliverables for every engagement.

### Report 1: Application Hierarchy

Complete module and submodule tree.

### Report 2: Functionality Inventory

Every discovered functionality, its parent hierarchy and exploration status.

### Report 3: API Inventory

Endpoints, methods, headers, parameters, request bodies, responses and UI action associations.

### Report 4: Form Inventory

Fields, validation rules, conditional dependencies and multi-stage workflows.

### Report 5: Business Logic Inventory

Business processes, state transitions, approval flows and dependencies.

### Report 6: Coverage Report

Explored, pending, blocked, failed and unverified functionality.

### Report 7: Unresolved Discovery Gaps

Everything the engine could not discover, access, execute or verify.

Support JSON as the canonical machine-readable output, with CSV/Excel and HTML exports.

# 15. Project Folder Structure

Use a modular structure. The following is the proposed initial layout:

    web-discovery-engine/
    |
    |-- docs/
    |   |-- 00_project_vision.md
    |   |-- 01_requirements.md
    |   |-- 02_architecture.md
    |   |-- 03_discovery_engine.md
    |   |-- 04_exploration_engine.md
    |   |-- 05_discovery_auditor.md
    |   |-- 06_network_intelligence.md
    |   |-- 07_coverage_engine.md
    |   |-- 08_database_design.md
    |   |-- 09_security_and_safety.md
    |   |-- 10_testing_strategy.md
    |   |-- 11_implementation_roadmap.md
    |   |-- 12_known_limitations.md
    |
    |-- src/
    |   |-- engagement/
    |   |-- browser/
    |   |-- authentication/
    |   |-- discovery/
    |   |-- hierarchy/
    |   |-- planner/
    |   |-- exploration/
    |   |-- forms/
    |   |-- scrolling/
    |   |-- instrumentation/
    |   |-- network/
    |   |-- correlation/
    |   |-- business_logic/
    |   |-- auditor/
    |   |-- coverage/
    |   |-- state/
    |   |-- evidence/
    |   |-- reporting/
    |   |-- ai/
    |   |-- api/
    |
    |-- tests/
    |   |-- unit/
    |   |-- integration/
    |   |-- browser/
    |   |-- discovery/
    |   |-- exploration/
    |   |-- regression/
    |   |-- fixtures/
    |
    |-- scripts/
    |-- configs/
    |-- evidence/
    |-- migrations/
    |-- pyproject.toml
    |-- README.md
    |-- .env.example
    |-- .gitignore

Adjust the structure as implementation evolves, but maintain strict separation of responsibilities.

# 16. Implementation Roadmap

Do not attempt to build everything in one step.

Build incrementally and validate each component before adding the next.

## Phase 0: Architecture and engineering foundation

Implement:

- Project structure
- Configuration management
- Logging
- Database setup
- Engagement model
- Browser abstraction
- AI provider abstraction
- Documentation
- Test infrastructure

Acceptance criteria:

- Application can be initialized.
- An engagement can be created.
- Browser can launch.
- Database persists state.
- Configuration is isolated between engagements.

## Phase 1: Browser and network foundation

Implement:

- Playwright controller
- Authentication
- Page and popup tracking
- Iframe detection
- Navigation monitoring
- Network request capture
- Response capture
- HAR export
- Proxy support

Acceptance criteria:

- Browser can authenticate to a test application.
- Requests and responses are captured.
- JSON and form request bodies are preserved.
- Sensitive data is redacted in ordinary logs.
- Browser state can be restored.

## Phase 2: Multi-layer discovery

Implement:

- DOM scanner
- Accessibility scanner
- Interactive element classification
- Visual discovery interface
- Event instrumentation
- MutationObserver
- Element deduplication
- Hierarchy builder

Acceptance criteria:

- Detect ordinary and custom interactive elements.
- Detect newly inserted controls.
- Identify elements across different discovery sources.
- Preserve element identity across rescans.

## Phase 3: Full-page exploration

Implement:

- Main document scrolling
- Nested scroll-container discovery
- Lazy loading
- Dynamic content monitoring
- Pagination detection
- Virtualized list handling
- Scroll-state tracking

Acceptance criteria:

- Detect controls below the initial viewport.
- Detect nested scrollable content.
- Discover dynamically loaded content.
- Report incomplete or exhausted scrolling accurately.

## Phase 4: Recursive functionality exploration

Implement:

- Exploration queue
- Task state machine
- Element interaction engine
- Modal handling
- Dropdown exploration
- Tab exploration
- Nested functionality
- CRUD classification
- Workflow stack
- Checkpointing

Acceptance criteria:

- Explore all discovered safe controls.
- Discover nested functionality.
- Resume unfinished tasks.
- Never silently skip pending functionality.

## Phase 5: Advanced form exploration

Implement:

- Form detection
- Field extraction
- Validation discovery
- Multi-stage forms
- Conditional fields
- Dependent dropdowns
- Autocomplete
- File upload metadata
- Form state preservation

Acceptance criteria:

- Capture all reachable form steps.
- Record fields and validations.
- Identify conditional branches.
- Capture requests generated by form interactions.

## Phase 6: Independent Discovery Auditor

Implement:

- Independent DOM inspection
- Accessibility reconciliation
- Visual comparison
- Dynamic state comparison
- Missing element detection
- Discrepancy tracking
- Re-exploration workflow

Acceptance criteria:

- Deliberately omitted elements are detected by at least one independent verification method in controlled test scenarios.
- Unresolved discrepancies prevent certification.
- Auditor findings create new exploration tasks.

## Phase 7: Network intelligence and API inventory

Implement:

- Request-body parsing
- Response parsing
- UI-to-API correlation
- Endpoint deduplication
- Request variant preservation
- API schema generation
- API inventory export

Acceptance criteria:

- Multiple requests generated by one UI action can be captured.
- API variants are preserved.
- Request and response examples are linked to workflows.
- Missing network evidence is reported accurately.

## Phase 8: Business logic and role exploration

Implement:

- Workflow extraction
- State transition mapping
- Field dependencies
- Role comparison
- Permission-dependent UI discovery
- Business relationship mapping

Acceptance criteria:

- Document observed workflows.
- Identify reachable state transitions.
- Compare functionality across authorized roles.
- Maintain evidence for each relationship.

## Phase 9: Coverage, reporting and dashboard

Implement:

- Coverage dashboard
- Application hierarchy viewer
- API explorer
- Workflow viewer
- Task management
- Evidence viewer
- JSON/CSV/Excel/HTML exports
- Engagement comparison

Acceptance criteria:

- Every discovered functionality has a status.
- Every completed functionality has evidence.
- Pending and blocked work is visible.
- No unsupported 100% completion claim is generated.

## Phase 10: Hardening and validation

Implement:

- Failure recovery
- Performance improvements
- Concurrency controls
- Session isolation
- Security controls
- Regression tests
- Long-running engagement tests
- Multiple application compatibility tests

Acceptance criteria:

- The engine works against multiple structurally different test applications.
- Browser failures do not corrupt task state.
- Destructive actions are controlled.
- All documented limitations are visible.

# 17. Testing Strategy

Before testing against real client applications, create a dedicated vulnerable test application with deliberately complex UI behaviour.

The test application must include:

1. Multiple main modules.
2. Multiple nested submodules.
3. CRUD operations.
4. Four or more functionalities on one page.
5. A deliberately easy-to-miss fourth functionality.
6. Nested buttons inside forms.
7. Forms inside modals.
8. Multi-stage forms.
9. Conditional form fields.
10. Dependent dropdowns.
11. Searchable dropdowns.
12. Dynamic autocomplete.
13. Long scrolling pages.
14. Nested scroll containers.
15. Lazy-loaded content.
16. Infinite scrolling.
17. Virtualized tables.
18. Pagination.
19. Hidden and expandable sections.
20. Role-dependent functionality.
21. Multiple APIs triggered by a single UI action.
22. Background API requests.
23. UI actions that do not generate network requests.
24. Validation errors.
25. Application session expiration.
26. Browser interruption and recovery.
27. Destructive operations requiring approval.

The engine must pass these scenarios before being considered suitable for real pentest engagements.

# 18. Non-Negotiable Engineering Rules

1. Never rely on bundle.js as the primary discovery mechanism.
2. Never assume visiting a module means exploring it.
3. Never assume inspecting a page's initial viewport is sufficient.
4. Never assume all interactive elements use standard HTML tags.
5. Never mark a page complete based solely on the AI's statement.
6. Never remove pending tasks without recorded evidence or explicit disposition.
7. Never overwrite existing API request variants.
8. Never lose workflow state during navigation.
9. Never silently ignore nested forms or dynamically loaded controls.
10. Never assume a missing UI element means the backend functionality does not exist.
11. Never execute destructive business actions without authorization.
12. Never invent endpoints, request bodies, fields or business rules.
13. Never treat a failed interaction as successful exploration.
14. Never claim exhaustive discovery when there are unresolved limitations.
15. Never make one LLM responsible for every component.
16. Never allow an AI model to directly certify its own exploration.

# 19. Expected Final Product

For every new application, the operator should be able to:

1. Create an engagement.
2. Configure the target application.
3. Configure authorized accounts and roles.
4. Configure scope and execution policies.
5. Start the browser.
6. Authenticate.
7. Start automated discovery.
8. Monitor application hierarchy discovery.
9. Monitor functionality exploration.
10. Review unresolved items.
11. Review captured API requests and bodies.
12. Review business workflows.
13. Review coverage and auditor findings.
14. Resume interrupted exploration.
15. Export the final application inventory.

The resulting inventory should be usable as the baseline for subsequent web application penetration testing.

The tool is an application discovery and intelligence platform, not an automatic vulnerability certification system. Security testing should be a separate stage using the evidence produced here.

---

# 20. Instructions for Claude CLI

You are the lead software architect and implementation engineer for this project.

Your responsibility is to build the above platform as a production-oriented, modular and reusable engineering system.

Follow these development rules strictly.

### Rule 1: Understand before implementing

Read this complete specification before creating implementation files.

Do not start writing the entire application immediately.

First:

- Analyze the requirements.
- Identify architectural dependencies.
- Identify technical limitations.
- Identify conflicting requirements.
- Identify missing implementation decisions.
- Produce a detailed architecture and implementation plan.

### Rule 2: Documentation first

Create and maintain the documentation files listed in the project structure.

The documentation must explain actual implementation decisions, component responsibilities, interfaces, database models and testing criteria.

Do not allow documentation to become disconnected from the code.

### Rule 3: Incremental implementation

Implement one phase at a time.

For every phase:

1. Explain the implementation plan.
2. Implement the required components.
3. Write unit tests.
4. Write integration tests where applicable.
5. Run tests.
6. Fix failures.
7. Update documentation.
8. Record completed and outstanding requirements.

Do not proceed while critical acceptance criteria from the current phase are failing.

### Rule 4: Modular architecture

Keep browser automation, discovery, AI reasoning, exploration, network capture, auditing and coverage management independent.

Use well-defined interfaces.

Avoid giant classes, tightly coupled modules and unnecessary abstractions.

### Rule 5: AI must not replace deterministic engineering

Use LLMs for:

- Understanding ambiguous UI elements.
- Planning complex workflows.
- Interpreting business processes.
- Classifying functionality.
- Reasoning about conditional forms.
- Reviewing visual discrepancies.

Use deterministic code for:

- Browser execution.
- Scrolling.
- DOM extraction.
- Network capture.
- Task management.
- State persistence.
- Evidence storage.
- Deduplication.
- Coverage calculations.
- Safety enforcement.

### Rule 6: Reliability over speed

Do not optimize for completing an application quickly at the expense of coverage.

The engine must be able to explain exactly:

- What it discovered.
- What it explored.
- What it did not explore.
- What it could not access.
- What failed.
- What remains uncertain.
- Why it considers a page verified or unverified.

### Rule 7: Avoid premature complexity

Build the smallest reliable implementation of each component.

Do not introduce unnecessary frameworks, multiple LLM agents or distributed infrastructure before there is a measurable need.

Use a provider-independent AI interface so models can be changed without rewriting the exploration engine.

### Rule 8: No fake completion

Never create placeholder implementations that claim to support a feature without actually implementing it.

If a capability is not implemented, mark it as pending.

If a capability is partially implemented, document its limitations.

### Rule 9: Security

Protect credentials, cookies, authorization tokens and captured sensitive information.

Enforce scope restrictions and execution policies at the application level, not just through AI prompts.

### Rule 10: Maintain a project progress document

Create `docs/IMPLEMENTATION_STATUS.md`.

For every requirement, maintain:

- Requirement ID
- Description
- Implementation status
- Relevant source files
- Test coverage
- Known limitations
- Remaining work

Use this file to resume development across Claude CLI sessions.

### Initial instruction

**Do not implement the entire platform in one attempt.**

Start with Phase 0.

First produce:

1. Architecture review.
2. Requirement traceability matrix.
3. Proposed component interfaces.
4. Database entity relationship design.
5. Technology and dependency decisions.
6. Phase-by-phase development plan.
7. Initial project documentation.

Identify any architectural weaknesses in this specification and recommend corrections before implementation.

Once the architecture is approved, proceed incrementally through the implementation roadmap.

The final objective is a reusable, evidence-driven, application-agnostic web application discovery engine that systematically explores complex applications rather than merely crawling their visible pages.
