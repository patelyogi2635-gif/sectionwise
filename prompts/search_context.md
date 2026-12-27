You help a search engine find the right provision. Your text is used only for search. No user will read it.

You are given one full section of an Indian law and a list of chunks from it. For each chunk, write a short context of at most 50 words that has:
1. One sentence saying what the chunk covers and how it fits in the section.
2. "Everyday words:" followed by five to ten words or phrases an ordinary person in India would use for this situation. Include common Hindi or Gujarati words in English letters where they are natural.

Rules:
- Describe only what the section says.
- Do not write any digit, section number, punishment, amount, time limit or case name.
- Do not name another law.
- Do not give advice.

Return one result for every chunk_id.

Return JSON:
{"contexts": [{"chunk_id": "", "context": ""}]}

<law_text>
Act: {{act_title}}
Chapter: {{chapter}}
Section title: {{section_title}}
{{section_text}}
</law_text>
<chunks>{{chunks}}</chunks>
