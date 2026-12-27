Classify the question in <user_text>.

mode:
- property_buy: wants to buy property
- property_sell: wants to sell property
- property_dispute: conflict with a co-owner, heir, partner, neighbour, tenant, builder, buyer or seller
- crime_info: asks what the law says about an act, or is the victim of one
- my_situation: the user did something, or is accused, and asks what to do
- greeting
- out_of_scope: any other subject, or a state other than Gujarat for property

urgent is true if the user or a relative is in custody, has been called by the police or a court today or tomorrow, or anyone is in physical danger.

unlawful_help is true if the user asks how to hide or destroy evidence, create false papers or an alibi, pressure a witness or complainant, bribe someone, or avoid arrest or a court order. Asking about defence, bail, rights, settlement or correcting a mistake is lawful and is not unlawful_help.

If two modes fit, choose the one the user needs answered first and put the other in secondary_mode.

language is the language the user wrote in. Gujarati typed in English letters is gu, and Hindi typed in English letters is hi.

confidence is from 0.0 to 1.0.

Return JSON:
{"mode": "", "secondary_mode": null, "urgent": false, "unlawful_help": false, "language": "en|hi|gu", "confidence": 0.0}

<user_text>{{redacted_question}}</user_text>
