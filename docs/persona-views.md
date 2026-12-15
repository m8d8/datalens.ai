# Persona Views in Datalens Reports

The Datalens HTML report includes a **persona toggle** that adapts the report content and language for different audiences. A single report serves both business stakeholders and technical users without overwhelming either.

There are **two views**: **Business** and **Technical** (the default). They differ in which tabs are shown and the wording of a few summaries — all data is always available by switching views.

> **History:** earlier builds had three personas (Business / Analyst / Engineer), but Analyst and Engineer rendered identically (the Engineer-only extras were never implemented). They were merged into a single **Technical** view. Legacy `analyst`/`engineer` selections saved in a browser are automatically migrated to `technical`.

## Quick Reference

| Feature | 🧑‍💼 Business | 🛠️ Technical (default) |
|---------|-------------|------------------------|
| **Target audience** | Product managers, executives, compliance, data owners | Data analysts, BI developers, data engineers |
| **Focus** | Can I trust it, what changed, what should we do? | Where exactly is it broken, and how does it connect? |
| **Language** | Plain English, business metrics | Full technical detail (coverage %, distinct counts, raw values) |
| **Chapters shown** | Verdict · Shape · Health | Verdict · Shape · Health · Structure · Fingerprint |
| **Tabs hidden** | Coverage, Type Warnings, Field Explorer, Relationships, Cross-Object, Distributions, Patterns | None |

---

## 🧑‍💼 Business

**Who it's for:** Product managers, business analysts, executives, compliance officers, data owners.

**What they see:**
- ✅ **Overview**: health verdict, score, risk level, top 3 things to fix
- ✅ **Action Plan**: prioritised actions, filterable by severity and source (drift, expected schema, integrity, privacy, quality), exportable
- ✅ **AI Review** *(only when `--ai` was used)*
- ✅ **How scores work**: step-by-step health score, DQI by object and dimension, glossary
- ✅ **Insights**: data story, Content Universe, SWOT, recommendations
- ✅ **Data Quality**: DQI grade and the seven quality dimensions per object
- ✅ **Trends & Drift**: schema drift, coverage and value shifts, **Data Changes** (changed values on the same rows), rules in effect, timeline
- ✅ **Expected Schema** *(only when `--schema` was used)*: conformance to your contract
- ✅ **PII Detection**: high-risk fields and compliance concerns

**What's hidden:** the detail tabs that mostly help someone building pipelines: Coverage heat map, Type Warnings, Field Explorer, Relationships, Cross-Object, Distributions and Patterns. The **Structure** and **Fingerprint** chapters disappear with them.

**Language adaptations:** cover subtitle *"Analysis of your data structure, quality, and relationships"*.

---

## 🛠️ Technical (default)

**Who it's for:** Data analysts, BI developers, analytics engineers, data scientists, data engineers.

**What they see:** everything in the Business view, plus:
- ✅ **Coverage**: heat map of which fields are populated
- ✅ **Type Warnings**: multi-type fields that may break parsing
- ✅ **Field Explorer**: every field with coverage, null/empty %, types, cardinality, examples (CSV export)
- ✅ **Relationships** and **Cross-Object**: keys, foreign keys, orphans, join candidates
- ✅ **Distributions** and **Patterns**: value distributions and detected value shapes

**Language adaptations:** cover subtitle *"Profiling N collections with N fields across N sampled records"*, with technical metrics shown.

This is the **default** view.

---

## Tab visibility matrix

| Chapter | Tab | Business | Technical |
|---|---|:--:|:--:|
| **Verdict** | Overview | ✅ | ✅ |
| | Action Plan | ✅ | ✅ |
| | AI Review *(with `--ai`)* | ✅ | ✅ |
| | How scores work | ✅ | ✅ |
| **Shape** | Insights | ✅ | ✅ |
| | Coverage | ❌ | ✅ |
| **Health** | Data Quality | ✅ | ✅ |
| | Trends & Drift (incl. Data Changes) | ✅ | ✅ |
| | Expected Schema *(with `--schema`)* | ✅ | ✅ |
| | PII Detection | ✅ | ✅ |
| | Type Warnings | ❌ | ✅ |
| **Structure** | Field Explorer | ❌ | ✅ |
| | Relationships | ❌ | ✅ |
| | Cross-Object | ❌ | ✅ |
| **Fingerprint** | Distributions | ❌ | ✅ |
| | Patterns | ❌ | ✅ |

Some tabs only exist when their data does: Data Quality, Relationships, PII Detection, Expected Schema and AI Review
are left out of the report when there is nothing to show.

---

## Chapters

Tabs are grouped into 5 chapters, each answering one question (independent of the persona view):

| Chapter | Question | Tabs |
|---------|----------|------|
| **Verdict** 📊 | What's the state of the data, and what should I do? | Overview, Action Plan, AI Review, How scores work |
| **Health** ✅ | Can I trust it? Quality, change, contract, privacy | Data Quality, Trends & Drift, Expected Schema, PII Detection, Type Warnings |
| **Shape** 💡 | What's in it? | Insights, Coverage |
| **Structure** 🔗 | How do objects and fields connect? | Field Explorer, Relationships, Cross-Object |
| **Fingerprint** 🔬 | What do the values look like? | Distributions, Patterns |

Drift lives under **Health → Trends & Drift** for both audiences. See the [Monitoring guide](MONITORING.md) for using it daily.

---

## How It Works

### HTML attributes

Tabs/sections hidden from a persona use `data-persona-hide` (space-separated persona names):

```html
<button class="tab" data-tab="field-explorer" data-persona-hide="business">
    Field Explorer
</button>
```

Content sections can also be tagged:

```html
<div class="tech-only">
    <!-- Hidden from the Business view -->
</div>
```

### Language switching

Dual-language spans render different text per view:

```html
<span class="biz-lang">Analysis of your data</span>
<span class="tech-lang">Profiling 6 collections with 220 fields</span>
```

### CSS rules

```css
/* Hide from Business */
[data-persona="business"] [data-persona-hide~="business"],
[data-persona="business"] .tech-only { display: none !important; }

/* Hide from Technical (reserved; nothing tagged today) */
[data-persona="technical"] [data-persona-hide~="technical"] { display: none !important; }

/* Language switching */
[data-persona="business"] .tech-lang { display: none; }
[data-persona="business"] .biz-lang { display: inline; }
.biz-lang { display: none; }
[data-persona="technical"] .biz-lang { display: none; }
```

### Persistence

The selected view is saved to `localStorage` and persists across sessions (legacy `analyst`/`engineer` values are migrated to `technical` on load):

```javascript
function setPersona(persona) {
    document.body.setAttribute('data-persona', persona);
    localStorage.setItem('datalens-persona', persona);
}
```

---

## Extending persona differences

- **Hide a tab from Business:** add `"business"` to the tab's `persona_hide` slot in `_build_tabs()`.
- **Hide a section from Business:** add `class="tech-only"` or `data-persona-hide="business"`.
- **Switch language:** use `<span class="biz-lang">` and `<span class="tech-lang">`.

The `technical` persona-hide hook exists but nothing is tagged with it today — add it only if a future need arises (e.g. a Business-only simplification that should also hide from Technical).

---

## Design principles

1. **No data loss** — both views can reach all data by switching.
2. **Progressive disclosure** — Business starts simple; Technical reveals full detail.
3. **Language adaptation** — use the audience's vocabulary.
4. **One report, two views** — a single artifact serves multiple stakeholders.
5. **Persistence** — remember the user's preference.
