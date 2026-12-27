Fill the fact schema for mode {{mode}} from <user_text>.

Facts:
- Record only what the user said. Use null for anything not stated.
- For each fact, copy the user's words that support it into "evidence".
- Keep dates as given. If only a month or year is known, set "precision" to month or year.
- For property_dispute, set relationship to co_owner, heir, firm_partner, neighbour, tenant, builder, other or null. If the user says only "partner", use null and ask.
- For my_situation, never ask whether the user did it. Ask only about the type of matter, dates, notices received and the stage of the case.

Questions:
- List at most three missing facts that would change which law applies, most important first.
- Write each as one short, plain question in {{language}}.
- If nothing important is missing, return an empty list.

Search queries:
- Write one to three short search queries in English, in the language a statute would use.
- Use more than one query only when the story holds separate legal issues, such as a co-owner dispute and a forged deed.
- Describe the act or the right. Do not write a section number unless the user wrote it.

Fact schema:
{{fact_schema}}

Return JSON:
{"facts": {}, "questions": [], "search_queries": []}

<user_text>{{conversation}}</user_text>
