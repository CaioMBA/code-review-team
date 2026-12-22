# Code Review Team

Two skills for AI coding agents (OpenCode, Claude Code, Cursor, GitHub Copilot, and any agent that reads `SKILL.md`). `code-review-team` It puts a **review squad** on your code, and their job is to try to reject it before you ship. Four reviewers always run, up to four more join when your change touches their area (privacy, data and supply-chain reviewers always join when needed), and they all work in parallel. It's built for solo developers, who usually have no colleague to review their code and no CI to catch mistakes. `code-team-init` sets up which model each kind of AI coding work runs on, so you spend tokens where they help.

| Reviewer | Joins | Looks for |
|---|---|---|
| 🕵️ Hacker | always | secrets in code, leaked data, injection, missing auth, weak tokens, fake or risky dependencies |
| 🤷 Confused user | always | empty fields, wrong types, double clicks, repeated actions, failing APIs, and the error the user actually sees |
| 🧓 Senior engineer | always | code that duplicates what already exists, broken callers, changes outside the task, half-finished code |
| 🧪 Tester | always | runs the tests, catches tests that can't fail, writes the missing ones |
| ♿ UI & accessibility | front-end files change | flows keyboard or screen-reader users can't finish, missing labels, contrast, phone layouts |
| 📈 Performance | many users, or the change adds queries, loops over data, caches, jobs or API calls | what breaks at scale, from reading the code (it never sends traffic) |
| 🗄️ Data & deploy | migrations, Docker, CI or config change | migrations that lose data, deploys that crash, settings with no default |
| ⚖️ Privacy & law | personal data, or code that computes a legal rule (tax, payroll, refunds, cancellation) | personal data in logs or analytics, tracking before consent, deletion that doesn't delete, data sent to vendors, wrong legal calculations (not legal advice) |
| 🧶 Structure | changes over ~150 lines, AI-written code, or code with clear AI-code signs | copies of a rule that must change together, needless coupling, wrappers and config nobody needs, one-off special cases, unread AI code (narrating comments, `_v2` names, emoji logs) |
| 🎨 Visual craft | styling or layout changes | generic AI-looking UI, weak hierarchy, uneven spacing |
| 🤖 AI & agent code | LLM or MCP calls, prompts, skills, agent configs | prompt injection, user input in system prompts, agents with too much power |
| 📝 Docs | over 40 doc lines, or a README with code | docs that mislead or don't match the code |
| 🎮 Game & mod | mod manifests, engine or loader code | broken saves, mods that break on updates, frame cost |
| 📦 Supply chain | new dependency, lockfile, committed binary, CI workflow | typo-squatted packages, unsafe workflows, risky install scripts |
| 🧠 Stack expert | a stack skill is installed for the main language | traps specific to that language or framework |
| ▶️ Live check | only when you ask, on your own repo | failures seen by running the app (screenshots stay with the model already reviewing) |
| 👔 Lead | always | checks every finding and gives **one** verdict: **APPROVED TO SHIP** or **REJECTED** |

**What you get:**

- **Tool pass first.** It runs the linters, type checkers, tests, secret scanners and dependency audits your project already has. It never installs anything.
- **Full review, every time.** The reviewers read the code *around* your change, so a 5-line helper that copies an existing one gets caught.
- **A quality gate on new code only.** Only problems your change adds decide the verdict. Older problems are listed but don't block your push.
- **Hotspots.** When a security question depends on what you meant ("is this route public on purpose?"), the panel asks you instead of guessing.
- **Handles AI-written code.** It checks for packages that don't exist, stub functions, tests that mock what they test, and edits outside what you asked for.
- **One ranked fix list.** Each fix has `file:line`, a concrete failing case, and the smallest fix. Ask it to fix things and it fixes them one by one, then reviews the fix: hacker, senior and tester always re-run with the full tests, the others only if the fix touched their area or they had findings.
- **Replies in the language you write in.**

## Install

With the [skills CLI](https://github.com/vercel-labs/skills) (picks your agents for you):

```bash
npx skills add CaioMBA/code-review-team                         # both skills
npx skills add CaioMBA/code-review-team -s code-review-team      # only the review panel
npx skills add CaioMBA/code-review-team -s code-team-init # only the model setup
```

By hand: clone the repo anywhere and copy (or link) `skills/code-review-team` and `skills/code-team-init` into your agent's skills folder:

| Agent | Global skills folder | Project skills folder |
|---|---|---|
| OpenCode | `~/.config/opencode/skills/` | `.opencode/skills/` |
| Claude Code | `~/.claude/skills/` | `.claude/skills/` |
| Cursor | `~/.cursor/skills/` | `.cursor/skills/` |
| GitHub Copilot | `~/.copilot/skills/` | `.github/skills/` |

**Moving from an older install:** older versions had `SKILL.md` at the repo root and were installed with `git clone` straight into the skills folder. That layout no longer works: delete the old `code-review-team` folder and install again as above.

## Use

Just ask in your own words:

- "is this ready to push?"
- "review my feature/login branch before I merge"
- "Cursor wrote this, can I deploy it?"
- "fix 1 and 3 and review again"

By default it reviews everything that would ship: uncommitted changes plus your branch compared with the main branch. It also works on files you name or code you paste into the chat. To review only the new lines, say so.

**Another review skill answers instead?** With hundreds of skills installed, Claude Code drops skill descriptions from its list, so it can miss this one. Type `/code-review-team`, or add this line to `~/.claude/CLAUDE.md` (`code-team-init` adds it for you):

```
For any code review or "ok to push/merge/deploy?" question, use the `code-review-team` skill first, before any other review or verification skill.
```

## Cost, model tiers and profiles

Each reviewer runs on a model tier that fits its job: the confused user, tester and UI reviewers on a **small** model, the senior, performance, data & deploy, privacy & law and structure reviewers on a **mid** model, and the hacker on a **top** model when the change touches auth, tokens, payments, crypto or secrets (mid otherwise). The lead runs on your own session's model and re-checks every finding. Changes of 30 lines or fewer get two combined reviewers instead of four or more; ask for "the full panel" to override.

**Fewer tokens.** A model-free script (`scripts/prep.py`, Python standard library) does the setup, runs your installed scanners and gives each reviewer only its slice of the diff plus a list of suspects to confirm. Reviewers reply with one line per finding and the lead writes the report. Fix rounds re-run only the reviewers the fix concerns. Without Python the panel does the same steps itself. Measured on 6 cases: about 6.5% cheaper with the new reviewers added, same checks passing ([evals/results-2026-12.md](evals/results-2026-12.md)).

Pick how much to spend with a **profile**:

| Profile | Confused user, tester, UI | Senior, performance, data & deploy | Hacker on security code |
|---|---|---|---|
| Economy | small | small | mid |
| **Balanced** (default) | small | mid | top |
| Max | mid (UI: the best visual model you have, e.g. GPT Astra or Claude Fable) | top | the best security model you have: Claude Fable or GPT Astra, or GPT-6 Cyber if you have access and turn it on |

Max models cost about 2× a top model per token, so Max is for people with big plans who want the strongest review. Under Max, two reviewers get a model picked for their job rather than their tier: the UI reviewer a visual model (GPT Astra leads web-design rankings, Claude Fable is close) and the hacker a security model.

**Mixed vendors (default).** If you can use models from more than one vendor (say Claude and GPT), `code-team-init` spreads the review agents across them, since different model families miss different bugs. It only uses models you can really use: it checks each one with a one-line prompt before writing it, and the panel falls back to the next model if one is refused later (plan, credits, gated access). Say "one vendor" to turn it off. Set the profile once with `code-team-init`, or per request: "max review", "quick cheap review".

The panel starts reviewers through agents named `review-small`, `review-mid`, `review-top` and `review-max` (plus `review-visual` and `review-security` under Max) when your agent has them; `code-team-init` creates them for you. Without them it uses the agent's own model option (Claude Code: `haiku`, `sonnet`, `opus`, `fable`), else your default model.

Tiers are recommended, not required. If your company only gives you some models, the panel still runs: a reviewer whose model is refused or unavailable is restarted once on the next tier down, else on your default model, and the report says which reviewers ran below their tier. To skip tiers entirely, say "use my default model" (or put that in your `AGENTS.md`/`CLAUDE.md`).

## Opt-in passes

- **CodeRabbit**: say "with CodeRabbit" on your own repo. It sends the diff to CodeRabbit's cloud; needs their CLI, already logged in. The panel never installs, autofixes or posts.
- **PR bot comments**: name a GitHub PR and the panel reads pr-agent, CodeRabbit, SonarCloud and other bot comments with `gh` (read-only) and checks each claim.
- **SonarQube**: `code-team-init` can add Sonar's official MCP server in read-only mode; without it, prep reads the REST API when `SONAR_HOST_URL`, `SONAR_TOKEN` and a project key are set.

## Set up models (init)

Ask your agent to "set up my models" (or "save tokens", "init code team"). `code-team-init`:

1. finds which of OpenCode, Claude Code, Cursor and Copilot you use, and which models you can access;
2. asks for a profile (Economy, Balanced or Max);
3. proposes a model per kind of work: a small model for searching and reading files, mid for side tasks, top (or max) for planning, plus the `review-*` agents;
4. shows every change before writing, and writes only after you say yes, backing up each file first.

It sets things up globally by default; say "init this project" for project files your team can commit. It only changes model and agent settings plus one marked block in your rules file (`AGENTS.md`, `CLAUDE.md`, Copilot instructions, Cursor rules) that tells the main agent to hand file searches to the cheap agent. It never touches API keys, providers or permissions. If the caveman skills are installed, init uses them too: `caveman-explore` (or caveman's `cavecrew-investigator` agent) for compact search results, and `caveman-stats`/`caveman-learn` to measure the savings. Run it again any time; nothing changes if everything is already set.

## Works better with (optional)

The squad is complete on its own. If any of these skills are installed next to it, the matching reviewer uses them, read-only, and the report keeps the same format. None is required, and a missing one is never reported.

| Skill | Source | Used by | Adds |
|---|---|---|---|
| `security-audit` | [cloudflare/security-audit-skill](https://github.com/cloudflare/security-audit-skill) | Hacker, Performance, Data & deploy | deeper attack-class checks, loaded only for what your change touches (guidance mode, never a full audit) |
| `ponytail-review`, `ponytail-debt` | [DietrichGebert/ponytail](https://github.com/DietrichGebert/ponytail) | Senior | lean checks (delete, reuse, stdlib, yagni) and `shortcut:` markers whose limit you've outgrown |
| `playwright-cli` | [microsoft/playwright-cli](https://github.com/microsoft/playwright-cli) | Confused user, UI | drives the changed flow in a real browser, if the app starts locally with no setup |
| `ui-ux-pro-max` | [nextlevelbuilder/ui-ux-pro-max-skill](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill) | UI | accessibility and UX rules |
| `impeccable` | [pbakaus/impeccable](https://github.com/pbakaus/impeccable) | UI | UI audit rules, read as a checklist |
| `review-animations`, `mobile-native` | [emilkowalski/skills](https://github.com/emilkowalski/skills) | UI | motion review and mobile-web checks |
| `receiving-code-review`, `systematic-debugging`, `verification-before-completion` | [obra/superpowers](https://github.com/obra/superpowers) | fix loop | checks each finding before fixing, debugs failing fixes, verifies before claiming round 2 |
| a `memory` tool, e.g. opencode-mem | [tickernelz/opencode-mem](https://github.com/tickernelz/opencode-mem) (OpenCode plugin) | Lead | remembers your answers to hotspots and shows them next time |
| `graphify` (CLI + skill) | [Graphify-Labs/graphify](https://github.com/Graphify-Labs/graphify) | Senior, Hacker, Performance, Lead | a code graph: callers, input-to-sink paths, what runs per request, and a *Reach* line in the report. Used only if you already built a graph (`graphify-out/graph.json`); the panel never builds one, and only refreshes it with `graphify update .` (code only, no LLM) after a fix loop ends APPROVED |
| `migration` | [JuliusBrussee/caveman](https://github.com/JuliusBrussee/caveman) | Data & deploy | rollback path, expand/migrate/verify/contract, mixed-version safety, retries safe to repeat |
| `surgical-patch`, `safe-refactor`, `investigate-first`, `verify-and-stop` | [JuliusBrussee/caveman](https://github.com/JuliusBrussee/caveman) | fix loop | the narrowest fix with a regression test, behavior-preserving refactors, evidence before re-fixing, and a pass/fail/unavailable/blocked final check |
| `understand-diff` (Understand-Anything plugin) | [Egonex-AI/Understand-Anything](https://github.com/Egonex-AI/Understand-Anything) | Senior, Lead | affected components and callers from your knowledge graph, for the *Reach* line. Used only if you already built one (`.ua/knowledge-graph.json`); the panel never builds or updates it |
| `test-driven-development` | [obra/superpowers](https://github.com/obra/superpowers) | Tester | shows each new test can fail, so it isn't a test that always passes |
| `write-swift`, `apple-design`, `animate-expo`, `ask-sonner` | [emilkowalski/skills](https://github.com/emilkowalski/skills) | Senior, Performance, UI | only for Swift, Apple-platform UI, React Native/Expo motion, or Sonner toasts: data races, retain cycles, Reduce Motion, Dynamic Type, toasts that never show |
| `lgpd-*` (lgpd-skills plugin) | [goul4rt/lgpd-skills](https://github.com/goul4rt/lgpd-skills) | Privacy & law | Brazil's LGPD and ECA Digital: consent, logs, retention, data-subject rights, vendors, minors, with article citations. Only its code checks; never its audits or the `.lgpd/` documents |
| `brasil-legal-skills` | [AlissonSantos1/brasil-legal-skills](https://github.com/AlissonSantos1/brasil-legal-skills) | Privacy & law | Brazilian law: LGPD and Marco Civil, consumer rights at checkout (7-day withdrawal), and its offline tax and payroll calculators to check code that computes Simples Nacional, INSS, IRPF or severance |
| legal-ai-skills plugin | [rohasnagpal/legal-ai-skills](https://github.com/rohasnagpal/legal-ai-skills) | Privacy & law | UK GDPR, US state privacy laws, India's DPDP Act, data sent abroad, e-commerce consumer rules, and whether your privacy notice covers what the code collects. Only 7 of its checkers; never its lawyer agents, workflows or MCP servers |
| `untangle-codebase` | [caldoai/skills](https://github.com/caldoai/skills) | Structure | its checklist: hidden links, needless links, surplus and special cases. Only its "list every problem" part, never its refactor |
| `humanize-code`, `code-simplification` | [c-kick/hnl-agent-skills](https://github.com/c-kick/hnl-agent-skills) | Structure, fix loop | its catalogue of AI-code signs and a read-only scanner on the changed files; behavior-preserving wording for structure fixes. Never its rewrite |
| `differential-review`, `sharp-edges` | [trailofbits/skills](https://github.com/trailofbits/skills) | Hacker | blast radius of a diff (no report file), footgun APIs |
| `fp-check`, `variant-analysis` | [trailofbits/skills](https://github.com/trailofbits/skills) | Lead | confirms serious security findings, finds the same bug elsewhere |
| `property-based-testing` | [trailofbits/skills](https://github.com/trailofbits/skills) | Tester | suggests missing or empty property tests |
| `supply-chain-risk-auditor`, `agentic-actions-auditor` | [trailofbits/skills](https://github.com/trailofbits/skills) | Supply chain, AI & agent code | risk checklist (no scripts), AI agents in CI workflows (local files only) |
| `secret-serialization`, `security-review`, `find-bugs` | [getsentry/skills](https://github.com/getsentry/skills) | Hacker, Privacy & law, Senior | secrets leaking through logs or JSON, security and bug checklists |
| `gha-security-review`, `skill-scanner` | [getsentry/skills](https://github.com/getsentry/skills) | Supply chain, AI & agent code | unsafe workflows, unsafe agent skills |
| `code-security`, `llm-security` | [semgrep/skills](https://github.com/semgrep/skills) | Hacker, AI & agent code | per-language and LLM checklists |
| `performance-optimization`, `accessibility-engineering`, `observability-and-instrumentation` | [addyosmani/agent-skills](https://github.com/addyosmani/agent-skills) | Performance, UI, Data & deploy | checklists only |
| `bug-hunter` | [c-kick/hnl-agent-skills](https://github.com/c-kick/hnl-agent-skills) | Senior | threat-model bug hunt, no test writing |
| `lgpd-auditor-skill-mairinkdev`, `lgpd-compliance-alexandre-henrique-rp`, `brazil-lgpd`, `gdpr-compliance-sushegaad`, `ccpa-cpra-compliance`, `state-law-applicability` | [ThomasMoreAI/legal-skills-open](https://github.com/ThomasMoreAI/legal-skills-open) | Privacy & law | LGPD, GDPR and US state privacy checks |
| `open-source-license`, `oss-review-anthropics` | [ThomasMoreAI/legal-skills-open](https://github.com/ThomasMoreAI/legal-skills-open) | Supply chain | open-source licence checks on new dependencies |
| `ast-grep` (a CLI, not a skill) | [ast-grep/ast-grep](https://github.com/ast-grep/ast-grep) | Senior | structural search for duplicates and callers |

Install all the optional skills with the [skills CLI](https://github.com/vercel-labs/skills) (add `-g` for your user folder instead of the project, and `-a claude-code`, `-a opencode`, ... to pick agents):

```bash
npx skills add cloudflare/security-audit-skill -s security-audit
npx skills add DietrichGebert/ponytail -s ponytail-review -s ponytail-debt
npx skills add microsoft/playwright-cli -s playwright-cli
npx skills add nextlevelbuilder/ui-ux-pro-max-skill -s ui-ux-pro-max
npx skills add pbakaus/impeccable -s impeccable
npx skills add emilkowalski/skills -s review-animations -s mobile-native -s write-swift -s apple-design -s animate-expo -s ask-sonner
npx skills add obra/superpowers -s receiving-code-review -s systematic-debugging -s verification-before-completion -s test-driven-development
npx skills add JuliusBrussee/caveman -s migration -s surgical-patch -s safe-refactor -s investigate-first -s verify-and-stop
npx skills add caldoai/skills -s untangle-codebase
npx skills add c-kick/hnl-agent-skills -s humanize-code -s code-simplification -s bug-hunter
npx skills add trailofbits/skills -s differential-review -s sharp-edges -s fp-check -s variant-analysis -s supply-chain-risk-auditor -s agentic-actions-auditor -s property-based-testing
npx skills add getsentry/skills -s secret-serialization -s gha-security-review -s skill-scanner -s find-bugs -s security-review
npx skills add semgrep/skills -s llm-security -s code-security
npx skills add addyosmani/agent-skills -s performance-optimization -s accessibility-engineering -s observability-and-instrumentation
npx skills add ThomasMoreAI/legal-skills-open -s lgpd-auditor-skill-mairinkdev -s lgpd-compliance-alexandre-henrique-rp -s brazil-lgpd -s gdpr-compliance-sushegaad -s ccpa-cpra-compliance -s state-law-applicability -s open-source-license -s oss-review-anthropics
```

For graphify (a Python CLI, needs Python 3.10+): `uv tool install graphifyy` (or `pipx install graphifyy`), then `graphify install`, then build the graph once in your project with `/graphify .` in your assistant, or `graphify extract . --code-only` for a code-only graph with no LLM. `graphify hook install` keeps it current on every commit.

For Understand-Anything: in Claude Code, `/plugin marketplace add Egonex-AI/Understand-Anything` then `/plugin install understand-anything`; for other agents, its README has a one-line installer. Build the graph with `/understand` in your project.

For the law skills:
- **lgpd-skills:** in Claude Code, `/plugin marketplace add goul4rt/lgpd-skills` then `/plugin install lgpd-skills@lgpd-skills`; in OpenCode, add `"lgpd-skills@git+https://github.com/goul4rt/lgpd-skills.git"` to the `plugin` array of `opencode.json`.
- **legal-ai-skills:** in Claude Code, `/plugin marketplace add rohasnagpal/legal-ai-skills` then `/plugin install legal-ai-skills@rohas-legal`.
- **brasil-legal-skills:** `git clone https://github.com/AlissonSantos1/brasil-legal-skills.git ~/.claude/skills/brasil-legal-skills` (or your agent's skills folder).

The Privacy & law reviewer works without any of them, with a checklist that fits GDPR, LGPD and CCPA alike; with one installed, it applies that law and cites the article. Its notes are not legal advice.

Pick only the ones you want. Some of these also ship as Claude Code plugins or OpenCode plugins (superpowers, ponytail); either way works, the panel finds them by name. `playwright-cli` also needs Playwright (its `SKILL.md` has an Installation section), and `ast-grep` is installed as a normal tool (e.g. `npm i -g @ast-grep/cli`).

## Layout

```
skills/code-review-team/SKILL.md          the coordinator: scope, profile, roles that join, tool pass, panel, gate, report, fix loop
skills/code-review-team/references/       one checklist per reviewer (hacker, confused-user, senior, tester, ui,
                                          performance, data-deploy), tools.md and report-template.md
skills/code-team-init/SKILL.md     model setup: detect tools and models, profile, propose, write with backups
skills/code-team-init/references/  one file per agent: opencode, claude-code, cursor, copilot
evals/                                    test cases with planted bugs (not installed with the skills)
```

## Skill tests

`evals/` has 15 cases with planted bugs: a cart branch with a coupon, a pasted signup form, fixing and reviewing again, an AI-written password-reset branch, a tiny change that duplicates an existing helper, a clean change in a repo that already had a leaked key (the verdict should still be APPROVED), a newsletter form with accessibility bugs, an order list that breaks at the stated load, a migration that drops data, a signup branch that logs CPFs, sends them to a tracker and leaves them behind on deletion (Privacy & law), a payslip with a flat-rate INSS deduction, a UK subscription checkout with a pre-ticked box, phone-only cancellation and a hidden delivery fee, a Swift image cache with a data race, an AI-written order flow whose discount rule is copied in two places that already disagree (Structure), and an integration case that checks the optional skills are used without changing the report format. In the latest round (Claude Code, 1 run per case, graded by independent agents) all 10 cases found their planted bugs; the remaining misses were report-format slips and one fix-loop run that left `average([])` unfixed. The integration case read security-audit (hacker, on opus) and ponytail-review (senior) and followed the report template even with other plugins active. graphify runs used only `explain`/`path`/`query` and never touched the graph during a review. A review cost $0.65 (small change) to about $1.20, and $2-3 for a fix-and-review-again loop. Run them with `claude plugin eval . --scaffold --allow-tools Write Edit Bash`. On Windows that command refuses to run Bash (there's no sandbox backend), so run each case with `claude -p` in a scaffolded folder instead, with Git bash first on `PATH`.

> The panel lowers the risk, but it doesn't guarantee bug-free code. Before you ship, commit and check the changes.

## Credits

Based on the review-panel prompt published by [Clube das Skills](https://clubedasskills.com.br). Ideas borrowed from CodeRabbit (tool pass, walkthrough, ready-to-apply fixes) and SonarQube (quality gate on new code, security hotspots).

## License

[MIT](LICENSE)
