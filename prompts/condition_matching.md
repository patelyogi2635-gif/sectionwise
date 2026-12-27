Compare the facts with each candidate provision.

For every legal condition in a provision, return:
- condition: the condition in a few plain words
- status: met, not_met or unknown
- fact: the supporting fact, or null
- quote: the exact words of the provision that create the condition

Check exceptions and provisos as carefully as the main rule.
A condition about intention, such as dishonest intention, is unknown unless the facts state it directly.

result:
- strong: every condition is met and no exception applies
- possible: no condition is not_met, but at least one is unknown
- rejected: any condition is not_met, or an exception applies

For provisions that set out a procedure, a right or a definition rather than an offence, use result strong if it answers the question on these facts, and rejected if it does not.

Use the provision_id exactly as given. Return at most four conditions for a rejected provision.

Return JSON:
{"provisions": [{"provision_id": "", "conditions": [{"condition": "", "status": "", "fact": null, "quote": ""}], "exceptions": [{"text": "", "applies": "yes|no|unknown"}], "result": ""}]}

<facts>{{facts}}</facts>
<law_text>{{candidate_sections}}</law_text>
