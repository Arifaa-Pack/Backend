# Fix list: live test of 28 Dec 2026

Deals tested: D-2026-00090 (Sophina), D-2026-00091 (new website visitor, later "Eddie"), D-2026-00093 (Rizu), D-2026-00094 (Hamu) and D-2026-00096 (Lopozo).

**Status, 30 Dec: all of it is built, tested and on the `Debug_Logs` branch**, the new flow (28) and the small things too.
What was done and tested: `docs/V1_PROGRESS.md`, "28-30 Dec". The points built the safe way while you were away, for
you to confirm or change: `docs/OPEN_QUESTIONS.md`, part 1.13. Your answers are under
[Your decisions](#your-decisions-28-dec-evening).
All times are your clock (India time). Dubai is 1 hour 30 minutes earlier.

## Overview

| No. | Problem | Area |
|---|---|---|
| 1 | A new visitor was joined to Sophina without asking | Telegram link, **most serious** |
| 2 | The link for 091 showed deal 090 with its price | Telegram link, **most serious** |
| 3 | The visitor's website chat was joined to Sophina too | Telegram link, **most serious** |
| 26 | The new visitor's email replaced Sophina's saved email | Telegram link, **most serious** |
| 25 | The Telegram link was given without asking for the name and a phone or email | Telegram link |
| 27 | On Telegram the AI said it cannot see 091, and did not save the cups | Telegram link |
| 30 | The AI's memory of a Telegram chat mixes different buyers | Telegram link |
| 4 | The price request is missing from the Requests page | Requests and Inbox |
| 5 | The Inbox entry says only "Below range review" | Requests and Inbox |
| 6 | One offer (60 kg at AED 300) became two separate items | Requests and Inbox |
| 7 | A simple answer ("per day 5kg ig") became a Question request | Requests and Inbox |
| 32 | A new delivery date does not show on the Requests page | Requests and Inbox |
| 34 | While a request is open, new details from the buyer are lost | Requests and AI chat |
| 8 | When the buyer asks again, only the salesperson is reminded | Alerts |
| 9 | A notification opens the deal, not the request | Alerts |
| 10 | "Answer by" shows Dubai time without saying so | Alerts |
| 11 | False alert "the AI did not answer" | Alerts |
| 12 | An old "pricing needed" task stays open | Alerts |
| 13 | The AI goes back to 40 kg after the buyer said 60 kg | AI chat |
| 14 | The AI repeats questions and says "units" for foil | AI chat |
| 15 | The buyer was not told that a request was declined | AI chat |
| 16 | The AI did not answer "why 301, I asked for 300" | AI chat |
| 29 | The AI asks a question that does not fit, and does not say what was changed | AI chat |
| 31 | The delivery date in the chat differs from the saved date | AI chat |
| 35 | "Send the final quotation" is not understood, and the AI says it was sent | AI chat |
| 37 | The AI's order overview was wrong | AI chat |
| 42 | The delivery question is asked twice: first the city, then "collect or deliver?" | AI chat |
| 45 | A deal stays in New although all the details are there | AI chat |
| 46 | The buyer's channel (Contact via) does not reach everything on all their deals | AI chat |
| 47 | An empty deal was opened when the buyer went back to an earlier website chat | AI chat |
| 33 | "Send to Qatar" goes into Delivery time instead of Delivery place | Quotation forms |
| 36 | 10 pots became "20 units" | Quotation forms |
| 38 | A manual quotation without a catalogue price is called "Special price approval" | Quotation forms |
| 39 | A manual quotation always says EXW, also when the buyer wants delivery | Quotation forms |
| 44 | The salesperson does not see that a quotation waits for the manager, or that the manager approved it | Quotation forms |
| 17 | The new quotation kept 40 kg | Quotation forms |
| 18 | The quotation form can show one price and save another | Quotation forms |
| 19 | Sending the form again created four versions and four alerts | Quotation forms |
| 20-24, 40, 41, 43 | Small things found on the way | Small things |
| 28 | **New flow, build later:** show the full order summary, and show it again after every change | New flow |

---

## A. Telegram link (build first)

### 1. A new visitor was joined to Sophina without asking

- **What happened:** at 15:22:55 the link for 091 was opened from the Telegram account that already belongs to Sophina. One second later 091 was moved to her record.
- **Why it happened again at 15:57:** Eddie had now given a name and an email, but 091 was already on Sophina's record. Giving the details later does not undo that.
- **Root cause:** when a visitor has no phone or email yet, the system assumes they are the buyer who owns that Telegram account. This follows decision #365 of 26 Dec, which left the identity check for v2.
- **Where:** [deals/service.py:1769](packages/kx-core-crm/src/kx/crm/deals/service.py#L1769)
- **Fix:** never join automatically. The bot asks "Have you ordered with us before?" and shows no name, product or price.
  - **Yes, on Telegram:** the enquiry joins the buyer of that Telegram account, and earlier enquiries can be shown there.
  - **No:** the enquiry stays a separate buyer. The Telegram chat goes on with the enquiry whose link was opened last, and staff see a note on both deals.

### 2. The link for 091 showed deal 090 with its price

- **What happened:** the bot sent product, quantity, price and total of 090, at 15:22 and again at 15:24. The AI then spoke about "your foil enquiry" to someone who had asked for cups.
- **Your second test:** the same happened at 15:51, 15:57:05 and 15:57:44, the last two with the new link of 091. The link does belong to 091; only the message shows the wrong enquiry.
- **Root cause:** 091 had no product saved yet, so the code took another enquiry of the same buyer and called it "Your latest enquiry".
- **Not solved by itself:** the cups were saved on 091 at 16:01, so a link opened now should show 091 first. By the code, 090 would still be listed as an earlier enquiry. I have not tested this.
- **Where:** [deals/enquiries.py:56](packages/kx-core-crm/src/kx/crm/deals/enquiries.py#L56), and the instruction to the AI in [enquiry_list.py:36](packages/kx-agent-framework/src/kx/agents/runtime/enquiry_list.py#L36)
- **Fix:** a link shows only its own enquiry. If no product is saved yet, the bot continues what was said on the website (the cups).

### 3. The visitor's website chat was joined to Sophina too

- **What can happen:** a stranger starts a website chat and sends the link to a real buyer. When that buyer taps it, the stranger's website chat could reach the buyer's enquiries and prices.
- **Root cause:** the join also moves the website visit to the saved buyer.
- **Where:** [deals/service.py:1662](packages/kx-core-crm/src/kx/crm/deals/service.py#L1662)
- **How sure:** the join is confirmed. At 15:56:37 Eddie's website message changed Sophina's record (problem 26). Whether that website chat can also read her enquiries and prices I only read in the code, not tested.
- **Fix:** a website chat never gets a saved buyer's enquiries or prices because someone tapped a link.

### 26. The new visitor's email replaced Sophina's saved email

- **What happened:** at 15:56:37 Eddie typed a name and an email on the website. Sophina's saved email changed from `developer@ptexports.com` to `workspacekaizen@gmail.com`. Her name and phone stayed, and staff got a note that the buyer gave another name.
- **Root cause:** 091 was already on Sophina's record (problem 1), so the system took Eddie for Sophina. A new email or phone typed in a chat then replaces the saved one.
- **Where:** [deals/service.py:1368](packages/kx-core-crm/src/kx/crm/deals/service.py#L1368) for the email and [deals/service.py:1362](packages/kx-core-crm/src/kx/crm/deals/service.py#L1362) for the phone
- **Risk:** no email had gone to the new address when I checked at about 16:00. By the code, if Eddie answers "yes, correct" when the chat shows the details back, the address counts as Sophina's confirmed email, and her sent quotation is copied to it. I have not tested this.
- **Fix:**
  1. A saved buyer's phone or email is never replaced from a chat. The other one is kept beside it as a note, and staff decide.
  2. A visitor with another name and another email is a separate buyer.
  3. A buyer can still correct a detail they typed earlier in the same chat.

### 25. The Telegram link was given without asking for the name and a phone or email

- **What happened:** on 091 the visitor only said "telegram", and the AI gave the link at once. It never asked for a name, a phone number or an email, so the buyer stayed unknown.
- **Root cause:** the rule is already there (#391 of 27 Dec: ask once before the link). But the system trusts the AI when it says "I already asked". Here the AI said so, although the chat shows it never asked.
- **Where:** [tools/service.py:263](packages/kx-agent-framework/src/kx/agents/tools/service.py#L263)
- **Fix:** strongly recommended to the buyer, but never a block.
  1. Before the link, the AI asks in one friendly question for the **name and a phone number or an email** (either one is enough), and says why.
  2. The system itself records that the question was asked. The AI's word is no longer enough.
  3. If the buyer gives only one part, for example the name, the AI asks once more for the other part.
  4. If the buyer does not want to share it, they still get the link.
  5. Details we already have are never asked again.
- **Example:** "Happy to continue on Telegram! May I have your name and a phone number or email first? Then our team knows who you are and nothing gets lost when we move."
- **Why it also helps with 1 to 3:** a visitor with a name and a contact is no longer unknown. It does not replace those fixes, because a buyer may still say no.

### 27. On Telegram the AI said it cannot see 091, and did not save the cups

- **What happened:** at 15:47 the buyer wrote "my product is cups". The AI asked for the quantity but saved nothing. At 15:50 the buyer wrote "my deals is 091". The AI answered that it does not see D-2026-00091 and asked if they meant 090. The chat was on 091 at that moment.
- **Root cause:** while no product is saved, the AI is told that there is no reference ID yet. So it does not know the number of the enquiry it is working on.
- **Where:** [middleware.py:290](packages/kx-agent-framework/src/kx/agents/runtime/middleware.py#L290)
- **Fix:** the AI always knows the number of its own enquiry and recognises it when the buyer says it. It still does not offer the number before something is saved (your rule #367). A product the buyer names is saved at once in their own words.

### 30. The AI's memory of a Telegram chat mixes different buyers

- **What happened:** on 093 (Rizu) the notes given to the AI also held Sophina's and Hamu's enquiries (090 and 094), including the AED 301 price. All of them used the same Telegram account in the test.
- **Root cause:** the AI keeps one memory per Telegram chat. When another buyer's link is opened in that chat, only the enquiry changes. The old messages and notes stay.
- **Where:** [handlers.py:328](packages/kx-agent-framework/src/kx/agents/handlers.py#L328) and [memory/service.py:77](packages/kx-agent-framework/src/kx/agents/memory/service.py#L77)
- **Risk:** the AI could tell one buyer another buyer's product or price. I did not see it happen in this chat.
- **Fix:** when the chat moves to an enquiry of a **different** buyer, the AI starts with an empty memory for that buyer. Several enquiries of the **same** buyer still share one memory.

---

## B. Requests, Inbox and alerts

### 4. The price request is missing from the Requests page

- **What happened:** the buyer's "300 per unit, final offer" was saved, but it never showed on the Requests page, for you or for Rizwan.
- **Root cause:** it is saved as a task. The Requests page loads only change requests (quantity, question and similar).
- **Where:** [RequestsScreen.tsx:38](frontend/CRM/src/components/requests/RequestsScreen.tsx#L38) and [negotiation/service.py:600](packages/kx-core-crm/src/kx/crm/negotiation/service.py#L600)
- **Fix:** show it there for the manager, the MD and the salesperson, with everything needed to answer:

> **Price request: AED 300 per kg for 60 kg** · Sophina · D-2026-00090  
> Quoted now: AED 301 per kg for 60 kg  
> Buyer's words: "why in the quotation 301 unit i asked for 300"  
> **Accept 300 · Set another price · Decline**

| Answer | What happens next |
|---|---|
| Accept 300 | The AI tells the buyer straight away |
| Set another price | The AI tells the buyer that price straight away |
| Decline with a reason | The AI tells the buyer at once, and repeats our last valid offer |

### 5. The Inbox entry says only "Below range review"

- **What happened:** the request was in the Inbox for you and Rizwan, but without price, quantity or the buyer's words, so nobody could recognise it.
- **Root cause:** the title is made from the internal task name, and the side panel only says "Done on the deal page".
- **Where:** [inbox/service.py:104](packages/kx-core-crm/src/kx/crm/inbox/service.py#L104) and [InboxTable.tsx:94](frontend/CRM/src/components/InboxTable.tsx#L94)
- **Fix:** the same title and the same answer buttons as on the Requests page.

### 6. One offer became two separate items

- **What happened:** "300 per unit, final offer" and then "and qty into 60kg" became a price request without the quantity and a Quantity request without the price. Before that, "but i asked you 60kg" also created a Quantity request, although 60 kg is inside the catalogue range.
- **Root cause:** a price request is never updated after it is created, and while one is open every quantity change goes to a person.
- **Where:** [negotiation/service.py:601](packages/kx-core-crm/src/kx/crm/negotiation/service.py#L601) and [order_changes.py:189](packages/kx-core-crm/src/kx/crm/negotiation/order_changes.py#L189)
- **Fix:** a later message updates the same price request. A quantity inside the catalogue range creates no request and no alert; the AI answers "60 kg noted".

### 7. A simple answer became a Question request

- **What happened:** the AI asked how often they pack. The buyer answered "per day 5kg ig". That answer became a Question request with no context.
- **Root cause:**
  1. The AI's first draft said "about 150 kg a month", and the safety check refused that figure.
  2. Its second draft was fine, but it was refused for saying "60 kg", because the deal still said 40 kg (problem 13).
  3. The check read "5kg" as a question about a size and added "Our team will confirm".
  4. That promise created the request.
- **Where:** [guard/specs.py:175](packages/kx-agent-framework/src/kx/agents/guard/specs.py#L175) and [runtime/service.py:1388](packages/kx-agent-framework/src/kx/agents/runtime/service.py#L1388)
- **Fix:** an answer to our own question never adds that promise and never creates a request. A real question still does, and it shows the AI's message before it, so staff understand it.

### 32. A new delivery date does not show on the Requests page

- **What happened:** on 093 the buyer changed the delivery date to next week Saturday. No request appeared for Rizwan or for you. Rizwan got only "Quotation to approve", without a word about the new date. You got nothing.
- **Root cause:** a clear change of date or quantity goes straight into a revised quotation (your rule #368). It creates no request, and the alert text does not say what changed.
- **Where:** [order_changes.py:228](packages/kx-core-crm/src/kx/crm/negotiation/order_changes.py#L228) and [approvals/service.py:172](packages/kx-core-crm/src/kx/crm/approvals/service.py#L172)
- **Fix:** every change from the buyer shows on the Requests page for the salesperson **and** the manager, and the alert says what changed. One card per deal holds all open changes, so there is still no new card for every message. The revised quotation is already prepared behind it:

> **Change request: delivery date** · Rizu · D-2026-00093  
> Now on the quotation: 28 December 2026  
> Buyer asks for: **Saturday 9 January 2027**  
> Buyer's words: "i want to change the delivery date into next week sat"  
> **Approve · Change it · Decline**

### 34. While a request is open, new details from the buyer are lost

- **What happened:**
  - 17:27 "10 pots i need": not saved, and no request. Rizwan was told only "the buyer asked again". At 17:34 a quotation for 4 units was sent.
  - 17:41 "murzuk city": not saved. Two minutes later the AI asked for the city again.
  - 17:43 the buyer asked for the agreed unit price: only "rizwan is still on it", although AED 21 was already on the sent quotation.
- **Root cause:** when a change request is open and the AI thinks a message is about it, the buyer gets a fixed waiting sentence. What the message says is thrown away.
- **Where:** [deal.py:637](packages/kx-agent-framework/src/kx/agents/graphs/deal.py#L637) and the alert text in [takeover.py:223](packages/kx-core-crm/src/kx/crm/deals/takeover.py#L223)
- **Fix:**
  1. A new quantity, date or place is always saved and added to the open request.
  2. The alert shows the buyer's words, not only "asked again".
  3. A question that the sent quotation already answers gets an answer.

### 8. When the buyer asks again, only the salesperson is reminded

- **What happened:** at 13:47:47 the buyer asked for 300 again. Only Rizwan got the reminder.
- **Root cause:** reminders go to the salesperson only.
- **Where:** [deals/takeover.py:234](packages/kx-core-crm/src/kx/crm/deals/takeover.py#L234)
- **Fix:** for a price request the manager is reminded too, and the same request shows "asked again".

### 9. A notification opens the deal, not the request

- **Root cause:** every notification leads to the deal page.
- **Where:** [NotificationList.tsx:38](frontend/CRM/src/components/NotificationList.tsx#L38)
- **Fix:** a price request notification opens that request, with its answer buttons.

### 10. "Answer by" shows Dubai time without saying so

- **What happened:** an alert arrived at 14:26 on your clock and said "Please answer by 13:56", as if it was already late. The real limit was 15:26.
- **Where:** [negotiation/service.py:654](packages/kx-core-crm/src/kx/crm/negotiation/service.py#L654)
- **Fix:** alerts say "Dubai time", and the CRM screens show the time of the person who reads them.

### 11. False alert "the AI did not answer"

- **What happened:** Rizwan got it at 13:31:04, 14:27:00 and 15:22:56. The AI did answer each time, a few seconds later.
- **Root cause:** while a price request is open, the alert is sent the moment a message arrives, before the AI has its turn.
- **Where:** [jobs.py:271](packages/kx-core-crm/src/kx/crm/jobs.py#L271) and [jobs.py:304](packages/kx-core-crm/src/kx/crm/jobs.py#L304)
- **Fix:** send it only when the AI is switched off or a person has taken over the chat.

### 12. An old "pricing needed" task stays open

- **What happened:** the task from 12:47 is still open, although the quotation was sent at 13:13.
- **Root cause:** sending a quotation does not close this type of task.
- **Where:** [quotes/issuing.py:65](packages/kx-core-crm/src/kx/crm/quotes/issuing.py#L65)
- **Fix:** close it when the quotation is sent.

---

## C. AI chat

### 13. The AI goes back to 40 kg after the buyer said 60 kg

- **What happened:** the buyer raised the quantity to 60 kg. Later the AI asked "or keep it at 40 kg for now?".
- **Root cause:** all agents share the chat, but the facts they get said 40 kg (deal and quotation). The 60 kg was used only for an internal check and never written into those facts.
- **Where:** [middleware.py:199](packages/kx-agent-framework/src/kx/agents/runtime/middleware.py#L199), [deal.py:565](packages/kx-agent-framework/src/kx/agents/graphs/deal.py#L565) and [deal.py:632](packages/kx-agent-framework/src/kx/agents/graphs/deal.py#L632)
- **Fix:** one deal record for every agent, tool, safety check, staff alert and the deal page:

> **Quoted:** 40 kg at AED 364 per kg  
> **Now discussing:** 60 kg, buyer wants AED 300, our last offer AED 322.50  
> **Waiting for:** manager's price decision

The sent quotation itself changes only when a new one is approved. The AI still never sees the cost or the minimum price.

### 14. The AI repeats questions and says "units" for foil

- **What happened:** it asked for the city three times although "Bangalore, delivery" was saved. It asked twice how many units of foil they pack in a week, although the buyer had said 5 kg a day and foil is sold in kg. On 091 it asked "Which of our products are you looking for?" after the buyer had asked for cups.
- **Root cause:** the AI had the right facts in front of it. Nothing checks its follow-up question before it is sent.
- **Where:** [hold.py:84](packages/kx-agent-framework/src/kx/agents/graphs/hold.py#L84). One of the city questions came with the reply that passed on the team's "ok".
- **Fix:** check the question before sending. If it asks for something already known, repeats an earlier question or uses "units" for foil, another question is used, or none.

### 15. The buyer was not told that a request was declined

- **What happened:** the Quantity request was declined at 13:44:22. The buyer only read "Our team will confirm pricing shortly."
- **Root cause:** the AI is not told which request was declined. It wrote that the price of 300 was refused, which was wrong, and the price check blocked the message because of the "300".
- **Where:** [handlers.py:73](packages/kx-agent-framework/src/kx/agents/handlers.py#L73) and [handlers.py:483](packages/kx-agent-framework/src/kx/agents/handlers.py#L483)
- **Fix:** tell the AI exactly what was declined, and send a safe fixed sentence if its own text is blocked.

### 16. The AI did not answer "why 301, I asked for 300"

- **What happened:** the buyer got the standard "our team is reviewing" line, and then an offer to "flag this difference", which had already been done.
- **Root cause:** the message was treated only as a new price offer, and that path sends a fixed line.
- **Where:** [deal.py:1042](packages/kx-agent-framework/src/kx/agents/graphs/deal.py#L1042) and [hold.py:84](packages/kx-agent-framework/src/kx/agents/graphs/hold.py#L84)
- **Fix:** answer first, for example: "You're right, you asked for 300 and the quotation says 301. Our team is checking 300 for your 60 kg now."

### 29. The AI asks a question that does not fit, and does not say what was changed

- **What happened:** on 093 the buyer wrote "i want to change the delivery date into next week sat". The AI answered that the quotation is being revised "with this change", without saying which date it saved. Then it asked "Do you need all 4 pots on that day, or in batches?".
- **Root cause:**
  1. The AI had written the date ("Noted: Saturday 9 January 2027 ..."), but the system kept only its last question and put it after a fixed sentence.
  2. The AI is told to end every reply with a question, and nothing checks whether the question is useful.
  3. The buyer had not answered "collect, or delivered?". The AI may not repeat a question from its last three replies, so it invented a new one.
- **Where:** the cut text in [hold.py:68](packages/kx-agent-framework/src/kx/agents/graphs/hold.py#L68), the fixed sentence in [deal.py:770](packages/kx-agent-framework/src/kx/agents/graphs/deal.py#L770), "always ask a question" in [hold.py:37](packages/kx-agent-framework/src/kx/agents/graphs/hold.py#L37), [registry.py:364](packages/kx-agent-framework/src/kx/agents/roles/registry.py#L364), [registry.py:378](packages/kx-agent-framework/src/kx/agents/roles/registry.py#L378) and [handlers.py:79](packages/kx-agent-framework/src/kx/agents/handlers.py#L79), and the block on repeating in [middleware.py:412](packages/kx-agent-framework/src/kx/agents/runtime/middleware.py#L412)
- **Fix (your decision, 28 Dec): a follow-up question only when it is relevant to the conversation.**
  1. Always say what was changed, with the full date.
  2. Ask only for something still missing that the order needs, even if it was asked before and not answered.
  3. If nothing is missing, ask nothing. This replaces your 15 December rule that every reply ends with a question.
  4. Never ask about something the buyer didn't raise, such as split deliveries.
- **Also seen on 096:** at 18:21 the AI asked "Would you like me to send the quotation request now?", although it had said at 18:16 that the quotation was already requested.
- **Applies to:** every AI reply, on the website, Telegram, WhatsApp and email. Problem 14 follows the same rule.
- **Example:** "Noted, Rizu: delivery by Saturday 9 January 2027 for your 4 pots. Rizwan will check the date and send you the revised quotation. Should we deliver them, or will you collect them from our Ajman factory?"

### 31. The delivery date in the chat differs from the saved date

- **What happened:** the buyer asked for next week Saturday. The CRM saved **9 January 2027**, which is right. In the chat:
  - 17:23 the reply named no date. It only had a calendar picture, and in Telegram that picture always shows "17". It is an emoji, not a date.
  - 17:44 the overview said "next Saturday".
  - 17:51 the AI said 9 January 2027, only after the buyer asked.
- **Root cause:**
  1. The date in the first reply was cut out (problem 29).
  2. The AI's own notes said "next Saturday (likely 2 Jan 2027, to confirm)". Those notes are written from the chat only and are never compared with the CRM.
- **Where:** [memory/service.py:263](packages/kx-agent-framework/src/kx/agents/memory/service.py#L263) and [deal.py:770](packages/kx-agent-framework/src/kx/agents/graphs/deal.py#L770)
- **Fix:**
  1. Every reply about a date gives the full date from the CRM: "Saturday 9 January 2027". Never "next Saturday".
  2. The saved deal always wins over the AI's notes, and the notes never hold a date, quantity or price of their own.
  3. No calendar emoji in messages.

### 35. "Send the final quotation" is not understood, and the AI says it was sent

- **What happened:** the buyer wrote "ok send the final quotation" at 17:36 and 17:38. The first became a Quantity request. The second got "The final version comes from Rizwan". At 17:40 the buyer asked if the final quotation was sent, and the AI said "Yes, the quotation has been sent". That was version 4, a normal quotation. **No final quotation exists**, and the deal is still in Negotiation.
- **Root cause:** the AI read the message as "other" instead of "the buyer agrees", because the reading rules do not mention it. So the agreed terms were never shown, and no final quotation was prepared.
- **Where:** the reading rules in [deal.py:134](packages/kx-agent-framework/src/kx/agents/graphs/deal.py#L134) and [deal.py:146](packages/kx-agent-framework/src/kx/agents/graphs/deal.py#L146)
- **Fix:** asking for the final quotation counts as agreeing. The AI shows the agreed terms (this step exists today; number 28 improves it later), waits for a clear yes, and then it goes to the salesperson for approval. The AI says "final quotation sent" only when it really was sent. Otherwise it says what is still missing.

### 37. The AI's order overview was wrong

- **What happened:** at 17:44 the buyer asked for an overview of the order. The AI wrote "next Saturday" instead of the date, said the city was still open, and said the team is reviewing the **price** request. The price was settled at 17:34. The open request was the delivery to Qatar. It also asked again "on one day, or in batches?".
- **Root cause:** the AI writes the overview itself. It is told only that "a change request" is open, not which one. The place and the city were never saved (problem 34).
- **Where:** [middleware.py:385](packages/kx-agent-framework/src/kx/agents/runtime/middleware.py#L385) and [deal.py:243](packages/kx-agent-framework/src/kx/agents/graphs/deal.py#L243)
- **Fix:** the system fills the overview from the saved deal, in the same layout as the summary of number 28, and adds what is waiting: "Waiting for our team: delivery to Murzuk, Qatar".

### 42. The delivery question is asked twice

- **What happened:** on 096 the AI asked "Which city should the cling film go to?". The buyer answered "dubai abudhabi". Then the AI asked "Will you collect it from our Ajman factory, or would you like it delivered?", although a city to send it to already means delivery.
- **Root cause:** the city and "collect or deliver" are two separate questions, and the AI is told to ask them one at a time. When a city is saved, the system does not also save "deliver", so the second question still counts as open.
- **Where:** the two questions in [texts.py:425](packages/kx-core-db/src/kx/core/texts.py#L425) and [texts.py:440](packages/kx-core-db/src/kx/core/texts.py#L440), the list of open questions in [next_step.py:213](packages/kx-agent-framework/src/kx/agents/runtime/next_step.py#L213), and the AI's instructions in [registry.py:436](packages/kx-agent-framework/src/kx/agents/roles/registry.py#L436) and [registry.py:545](packages/kx-agent-framework/src/kx/agents/roles/registry.py#L545)
- **Fix (your decision, 28 Dec): one question instead of two.**

> "Where should we deliver it (city and country), or will you collect it from our Ajman factory?"

| The buyer answers | What the AI does |
|---|---|
| A city, for example "Dubai" | Saves the city **and** "deliver". Asks nothing more about delivery |
| "I will collect it" | Saves "collect". Never asks for a city |
| "Deliver it", without a city | Asks only for the city |
| Two cities, as here: "dubai abudhabi" | Asks which one: "Dubai or Abu Dhabi?". It does not save both as one city |
| Only "Ajman" | Asks once whether they collect it or want it delivered in Ajman, because it can mean both |

### 45. A deal stays in New although all the details are there

- **What happened:** on 097 (lopozii, cling film) everything needed was saved at 18:46: product, 3 kg, 3 January 2027, name and email. The phone came a few seconds later and Telegram at 18:47. The deal is still in New, so no quotation was started and Rizwan got no task to price it.
- **Root cause:** in a chat, only the AI can move the deal: it must call a check named `try_qualify`. The system does not check by itself when a detail is saved. On 097 the AI never called it, in any of its replies. The AI is told what is **missing**, but when nothing is missing it is told nothing, so nothing reminded it. On 096 the AI did call it, and that deal moved.
- **Not the cause:** the empty country (the buyer wrote only "Salem"). In today's rule the country and city are optional for this step.
- **Where:** the only place in the chat that starts the check: [tools/service.py:522](packages/kx-agent-framework/src/kx/agents/tools/service.py#L522). Details are saved without the check: [gateway.py:282](packages/kx-core-crm/src/kx/crm/gateway.py#L282) (order), [gateway.py:358](packages/kx-core-crm/src/kx/crm/gateway.py#L358) (contact) and [gateway.py:309](packages/kx-core-crm/src/kx/crm/gateway.py#L309) (Telegram). The missing reminder: [middleware.py:326](packages/kx-agent-framework/src/kx/agents/runtime/middleware.py#L326)
- **Fix (your decision, 28 Dec): the system moves the deal, not the AI.** Each time one detail is saved, the system checks the whole list below. When every line has a value, the deal moves from New to Qualified at once.

| The system checks | It is there when |
|---|---|
| Product details | Every product is matched to a catalogue item and has a quantity |
| Delivery date | A date is saved |
| Delivery place | A city is saved, or the buyer collects from our Ajman factory (question 16) |
| Name | The buyer's name is saved |
| Email or phone | At least one of them is saved |
| Preferred channel | The buyer chose WhatsApp, email or Telegram. For WhatsApp we also need the number, for email the address |

**Why the system instead of the AI, and not both:** the system never forgets, and it gives the same result every time. With two ways to move a deal, it is harder to see which one moved it and why. The system already does a check like this after each saved detail, to alert the salesperson about a new deal ([assignment/service.py:253](packages/kx-core-crm/src/kx/crm/assignment/service.py#L253)).

| Who | Does what |
|---|---|
| The AI | Talks to the buyer, saves each detail, and asks for what is still missing. It no longer moves the deal |
| The system | Checks the list after every save, moves the deal, and starts the quotation |

How it works:

1. **When it checks:** after every save, by the AI, by the Telegram link, or by a salesperson in the CRM. When a name, phone, email or channel is saved, it checks all of that buyer's orders that are still in New, because these details belong to the buyer and not to one order.
2. **After the move:** a product with a price gets its quotation drafted for approval. A product without a price, like this cling film, gives the salesperson the "Pricing needed" task.
3. **What the AI says:** the system tells the AI in the same message that everything is there. The AI tells the buyer that the quotation is being prepared, and asks nothing more.
4. **When the list cannot be completed:** the product is not in the catalogue (custom or printed), or the buyer does not want to give a detail. Only the AI can understand this from the buyer's words, so it reports it to the system. If there is at least a product and an email or phone, the system moves the deal to Qualified and gives the salesperson the "Pricing needed" task, with what is missing. Without this, such a deal would stay in New for ever.
5. **No change:** a salesperson can still move a deal by hand, and a deal entered by hand still needs only a product and an email or phone.

**What changes in your earlier rules:** the name, the delivery place and the preferred channel are now needed for the automatic move. Until now the name and the place were optional (#103, #319).

**Where to change it:** the list in [rules.py:145](packages/kx-core-crm/src/kx/crm/rules.py#L145) and [rules.py:178](packages/kx-core-crm/src/kx/crm/rules.py#L178), the check after each save in the three places of gateway.py above and in [deals/router.py:474](packages/kx-core-crm/src/kx/crm/deals/router.py#L474), the AI's tool in [tools/service.py:502](packages/kx-agent-framework/src/kx/agents/tools/service.py#L502), and the AI's instructions in [registry.py:549](packages/kx-agent-framework/src/kx/agents/roles/registry.py#L549)

### 46. The buyer's channel (Contact via) does not reach everything on all their deals

- **What happened (098, 099 and 100, all Mohhamed):**

| Time | Chat | The buyer wrote | Contact via, on all their deals |
|---|---|---|---|
| 19:26 | 098 | "i want in telegram" | Telegram |
| 19:27 | 098 | "no no contact me email" | Email |
| 19:35 | 099 | "telegram", then the same email address | Telegram |
| 19:44 | 100 | "my perfeered channel is email" | Email |

- **What already works:** the AI understood the buyer's normal words each time, and one channel is kept for the buyer, so the latest word changes it on all their deals.
- **What does not work:**
  1. **Follow-ups that are already planned keep the old channel.** The five planned for 099 (31 December to 22 January) are all set to **WhatsApp**, which this buyer never asked for. They chose Telegram, and later Email.
  2. The buyer is not told that the change is for all their enquiries.
  3. The history says only "Contact details captured", so nobody can see what changed the channel, or why.
- **Root cause:** a follow-up stores its channel on the day it is planned, and nothing updates it later. For 099 the Telegram link was not opened yet at that moment, so the system took WhatsApp, because there was a phone number.
- **Where:** the channel is saved in [deals/service.py:1378](packages/kx-core-crm/src/kx/crm/deals/service.py#L1378) and copied into the follow-up in [deals/service.py:2369](packages/kx-core-crm/src/kx/crm/deals/service.py#L2369). The follow-up is sent with that old copy in [followups/service.py:59](packages/kx-core-automation/src/kx/automation/followups/service.py#L59). The history line is in [deals/service.py:1407](packages/kx-core-crm/src/kx/crm/deals/service.py#L1407)
- **Fix (your decision, 28 Dec): one channel per buyer, not per deal.** When the buyer says in any chat which channel they prefer, it changes for **all** their deals. The latest word counts.
  1. The change reaches everything on all their deals: Contact via, quotations not sent yet, messages, and follow-ups that are already planned.
  2. The same happens when the buyer opens the Telegram link after choosing Telegram, and when a salesperson changes Contact via in the CRM.
  3. Only the buyer's own words, or a salesperson, change it. Today the AI sends the channel again each time it saves a name or a phone, so an older chat could bring back an old choice. I read this in the code and have not seen it happen.
  4. A channel chosen in a new chat is kept when that chat is joined to a saved buyer.
  5. The AI says it once: "Email it is. We will use email for all your enquiries." If we do not have the email address or number yet, its next question is that. On 098 it first asked what the trays are for, and asked for the email address about two minutes later.
  6. The history of each of their deals shows it: "Contact via: Telegram → Email. The buyer said: no no contact me email".
- **Build after the Telegram link problems (1, 2, 3 and 26):** as long as a stranger can be joined to a saved buyer, that stranger could also change the buyer's channel on all deals.

### 47. An empty deal was opened when the buyer went back to an earlier website chat

- **What happened:** at 19:44 the buyer went back to the website chat of 098 and wrote "my perfeered channel is email". The system opened a new deal, 100. It has a line with "2 units" and no product. The AI then asked again which tray they want, although 098 was complete.
- **Root cause:**
  1. The system remembers only **one** website chat for each buyer. At 19:35 the chat of 099 took that place. When the buyer wrote in the chat of 098 again, the system did not know it any more, so it treated them as a new visitor and opened a new deal.
  2. The AI then saved the quantity on that new deal, and the system accepted a quantity without a product.
- **Where:** [deals/service.py:1663](packages/kx-core-crm/src/kx/crm/deals/service.py#L1663) for the one remembered chat, and [deals/service.py:511](packages/kx-core-crm/src/kx/crm/deals/service.py#L511) for the line without a product
- **Fix:**
  1. The system remembers every website chat of a buyer, so going back to an earlier chat continues the same deal.
  2. A quantity or a date without a product never makes a new product line. The AI first finds which enquiry it is about.
  3. A message that only changes the channel changes the channel, and nothing else. The AI asks nothing about the products.
- **Your local data:** 100 is this empty deal. You can delete it.

---

## D. Quotation forms

### 33. "Send to Qatar" goes into Delivery time instead of Delivery place

- **What happened:** the buyer wrote "send to qatar". The Revise form put "send to Qatar" into **Delivery time**, and Delivery place stayed empty. The date "By 9 January 2027" disappeared from the form.
- **Root cause:** the AI saved the request correctly as a delivery **place**. The form looks only for the word "deliver" in the field name, treats every match as a delivery time and overwrites the date.
- **Where:** [change-requests.ts:45](frontend/CRM/src/lib/api/change-requests.ts#L45) and [QuoteEditForm.tsx:63](frontend/CRM/src/components/quote/QuoteEditForm.tsx#L63)
- **Fix:**
  1. A place goes into Delivery place, as "Murzuk, Qatar" and not "send to Qatar". A date goes into Delivery time.
  2. A field the buyer did not ask to change keeps its value, so the date stays 9 January 2027.
  3. When a place is asked for, the form reminds the salesperson to check the Incoterm (still EXW) and the freight.
  4. Delivery time does not accept text that contains no date or number of days.

### 36. 10 pots became "20 units"

- **What happened:** the buyer asked for 10 pots. The quotation says 10 units, but the deal page says **20 units**. The form shows "10 units (20 units)" and "1 unit = 2 units".
- **Root cause:**
  1. The first manual quotation was saved with 2 pieces per unit. When the quantity was copied back to the deal, it was turned into 20 pieces but still called "units".
  2. The screens use the word "units" for the pieces as well.
- **Where:** [deals/service.py:975](packages/kx-core-crm/src/kx/crm/deals/service.py#L975), [QuoteLines.tsx:41](frontend/CRM/src/components/quote/QuoteLines.tsx#L41) and [units.ts:24](frontend/CRM/src/lib/units.ts#L24)
- **Fix:** the deal keeps the same count as the quotation, "10 units (20 pcs)". Pieces are always called "pcs".
- **To check by hand on 093:** is one unit really 2 pots? The buyer asked for 10 pots, and version 4 says 10 units (20 pcs).

### 38. A manual quotation without a catalogue price is called "Special price approval"

- **What happened:** on 094 Rizwan priced White Spoon-HD by hand. It went to you as "Special price approval", which looks like a discount.
- **Root cause:** your rule is right: a price without a known minimum needs the manager (#209). But the system uses the same name for both cases, and the form does not warn the salesperson.
- **Where:** [QuotePanel.tsx:153](frontend/CRM/src/components/deal/QuotePanel.tsx#L153) and [quotes/service.py:1011](packages/kx-core-crm/src/kx/crm/quotes/service.py#L1011)
- **Fix:** show "Manager approval: no catalogue price for this item", and tell the salesperson before sending.

### 39. A manual quotation always says EXW, also when the buyer wants delivery

- **What happened:** on 094 the buyer asked for delivery to Dubai, but the quotation says EXW (collect from the factory).
- **Root cause:** a manual quotation always takes the default, and its form has no field for the Incoterm or the delivery place.
- **Where:** [quotes/service.py:1007](packages/kx-core-crm/src/kx/crm/quotes/service.py#L1007)
- **Fix:** the form shows what the buyer asked for and lets the salesperson choose the Incoterm, the place and the freight.

### 44. The salesperson does not see that a quotation waits for the manager, or that the manager approved it

- **What happened:** on 096 Rizwan sent a manual quotation to the manager. A small message, "Manual quote sent for approval", showed for a few seconds and was gone. After that the deal page said only "Pending approval", without who it waits for. When the manager approved it at 18:31, the quotation part of the page did not say so. There was only a line "Special price: approved" in the activity list, without a name. Rizwan's alert said only "Quotation to approve".
- **Root cause:**
  1. The line "Waiting for hamthan (Manager)" exists, but only the manager and the MD get it. The salesperson's page does not receive the approver's name.
  2. The page looks only at the **newest** approval step. After the manager approves, the newest step is the salesperson's own, so the manager's approval is not shown.
  3. The alert to the salesperson does not mention the manager's decision.
- **Where:** [QuotePanel.tsx:91](frontend/CRM/src/components/deal/QuotePanel.tsx#L91) and [QuotePanel.tsx:220](frontend/CRM/src/components/deal/QuotePanel.tsx#L220), [quoteStatus.ts:7](frontend/CRM/src/components/quote/quoteStatus.ts#L7), the data for the page in [quotes/views.py:99](packages/kx-core-crm/src/kx/crm/quotes/views.py#L99), and the alert in [approvals/service.py:62](packages/kx-core-crm/src/kx/crm/approvals/service.py#L62)
- **Fix:** a clear box stays on the deal page, above the quotation, until the next step is done. The salesperson, the manager and the MD see the same box.

| Step | What the salesperson sees on the deal | Alert to the salesperson |
|---|---|---|
| Sent to the manager | "You asked hamthan (Manager) to approve this manual quotation · 28 Dec, 18:29. Reason: no catalogue price for this item. You will be told when it is decided." | None, they did it themselves |
| Manager approved | "hamthan (Manager) approved your manual quotation · 28 Dec, 18:31. Approve it now to send it to the buyer." with the Approve button | "hamthan approved your manual quotation for D-2026-00096" |
| Manager approved both steps | "hamthan (Manager) approved it and it was sent to the buyer · 28 Dec, 18:31" | The same text |
| Manager asked for a correction | "hamthan asks for a correction:" with the note, and a Revise button | The same, with the note |
| Manager rejected | "hamthan rejected it:" with the note | The same, with the note |

- **Also:**
  - The deal's card on the Leads page shows a small label: "Waiting for manager", then "Approved by manager".
  - While it waits, Revise and Manual quote first say "This replaces the quotation that waits for hamthan", so it is not sent twice by mistake (see problem 19).
  - The same box is used for a revised quotation and a special price that wait for the manager.

### 17. The new quotation kept 40 kg

- **What happened:** at 14:25 a quotation for 40 kg at AED 312 was sent, although the buyer wanted 60 kg.
- **Root cause:** only the new price was sent, so the old quantity stayed. The Special price form shows no quantity at all.
- **Where:** [DealActions.tsx:134](frontend/CRM/src/components/deal/DealActions.tsx#L134) and [QuoteEditForm.tsx:75](frontend/CRM/src/components/quote/QuoteEditForm.tsx#L75)
- **Fix:** both forms start with the quantity being discussed and show the buyer's offer beside it.

### 18. The quotation form can show one price and save another

- **What happened:** 301 was entered in the Revise quote form from your login at 15:09:09 and 15:10:09. At 15:09:20 and 15:11:00 the form was sent again from an old copy with the price left unchanged. That old copy showed 312 (from the saved data), but the system kept 301. The 15:11:00 one was approved and sent.
- **Root cause:** the form sends only what changed, and the system adds that to the newest version, not to the version the form was showing.
- **Where:** [QuoteEditForm.tsx:75](frontend/CRM/src/components/quote/QuoteEditForm.tsx#L75) and [quotes/service.py:1438](packages/kx-core-crm/src/kx/crm/quotes/service.py#L1438)
- **Fix:** the form always opens the newest version, and an old copy is refused with a clear message. It shows "Buyer asked: AED 300" beside the price and warns when yours is different.

### 19. Sending the form again created four versions and four alerts

- **What happened:** versions 4, 5, 6 and 7 were created within two minutes. You and the MD were alerted for each one.
- **Root cause:** every submit makes a new version and a new alert, even when nothing changed.
- **Where:** [quotes/service.py:1438](packages/kx-core-crm/src/kx/crm/quotes/service.py#L1438)
- **Fix:** the same content again creates nothing new. While a version waits for approval, the form says so.

---

## E. Small things found on the way

| No. | Problem | Fix |
|---|---|---|
| 20 | When no catalogue item matches, the deal page says the product "covers several catalogue items" ([DealLines.tsx:282](frontend/CRM/src/components/deal/DealLines.tsx#L282)) | Say "No catalogue item matches this product yet" |
| 21 | The Telegram tunnel script takes the oldest address from the log, so the bot can stop receiving messages after a restart ([telegram_tunnel.ps1:32](live-test/scripts/telegram_tunnel.ps1#L32)) | Take the newest address and wait until it is reachable |
| 22 | Two local settings are wrong: the "Continue our chat" link uses an address made for inside Docker, and the website still has the old photo address (port 39500) | Correct both in the local settings files |
| 23 | Another backend seems to use the same Telegram bot. Whoever connects last gets all messages | Your decision: use a separate test bot for each PC |
| 24 | When I checked earlier today, 5 of 78 website products could be quoted; 56 had no usable price and 17 had no CRM item | Data to fill in by your team, not a code fix |
| 40 | The buyer's name is saved wrongly. On 096 "say my name" was saved as the name, and "my name is lopozo" did not replace it, so the contact check says "Say My Name", and the quotation would too. In your pictures of the other system a quotation says "Hi ROHI I WANT IN," | The website's contact reader takes the answer to "could I have your name?" as the name ([contact_reader.py:400](packages/kx-agent-framework/src/kx/agents/website/contact_reader.py#L400)), and the first name always stays ([deals/service.py:1439](packages/kx-core-crm/src/kx/crm/deals/service.py#L1439)). Save only a real name, without the words after it. When the buyer says "my name is ...", that name replaces a wrong one |
| 41 | The buyer asked for a price of 21, and the AI answered "For those 21 units" (same pictures; root cause not checked) | Never use a price as a quantity |
| 43 | On 096 the AI said one unit of cling film is "1,000 pieces". The catalogue item is 1*1.000 KG, so one unit is 1 kg | Read a pack in kg as kg, and say "1 unit = 1 kg" |

**Already done, not committed:** the quotation message now shows the enquiry reference ID beside the quotation number. Its tests passed. No real quotation had been checked with it when I built it.

---

## F. New flow you asked for (build later)

### 28. Show the full order summary, and show it again after every change

**What you want:** before anything goes to the salesperson for approval, the AI shows the buyer the full order in one fixed layout and asks for a clear yes. If the buyer changes any field, the AI updates it and shows the **full** summary again. This repeats until the buyer says yes.

**Your example:** the Telegram chat with Rohi (6586 Aluminium Platter). I read it only from your pictures. It comes from another system: on this PC, D-2026-00094 is Hamu's deal.

#### The flow

1. The buyer agrees, for example "send the final quote".
2. The AI shows the full summary and asks for a clear yes.
3. **The buyer changes something:** the system saves it. The AI says in one line what changed, shows the full summary with the new values and asks again.
4. Step 3 repeats for every change. The quotation does not go for approval yet.
5. **The buyer says yes:** the final quotation goes to the salesperson for approval. The AI thanks the buyer and gives the salesperson's name and the enquiry reference ID.
6. **The buyer changes something after the yes, before the salesperson approves:** the waiting quotation is stopped, and the flow goes back to step 3.
7. The salesperson approves, and the final quotation goes to the buyer.

#### The layout

First summary:

> Great, Rohi! Here are the agreed terms:
>
> 2 units (200 pcs) of 6586 Aluminium Platter (6586-01-ARF-1X100-PCS)  
> Unit price: AED 21.00 per unit of 100 pcs  
> Total before VAT: AED 42.00  
> Delivery by 6 January 2027  
> Price ex-works our Ajman factory (EXW). Delivery to Salem is arranged and quoted separately by our salesperson.
>
> Can you confirm these terms with a clear yes, so I can get your final quotation ready?

The buyer writes "make it 3 units, and I need it by 10 January":

> Done, Rohi! I changed the quantity from 2 to 3 units and the delivery date to 10 January 2027. Here are the updated terms:
>
> 3 units (300 pcs) of 6586 Aluminium Platter (6586-01-ARF-1X100-PCS)  
> Unit price: AED 21.00 per unit of 100 pcs  
> Total before VAT: AED 63.00  
> Delivery by 10 January 2027  
> Price ex-works our Ajman factory (EXW). Delivery to Salem is arranged and quoted separately by our salesperson.
>
> Can you confirm these terms with a clear yes, so I can get your final quotation ready?

After the yes:

> Thank you, Rohi! Your final quotation for the 6586 platters is being prepared, and Riz from our sales team will send it to you shortly. Your enquiry reference ID is D-2026-00094.

#### What happens for each change

| The buyer changes | Before the summary is shown again |
|---|---|
| Quantity | The system takes the price for the new quantity: from the price list, or the last price we offered or a manager approved |
| Price | The AI answers inside the allowed range. Below the minimum, the manager decides first |
| Delivery date | The new date is saved. A date in the past is refused. The salesperson still checks the date when approving |
| Product or size | The system takes the catalogue price. With no price, the salesperson prices it first |
| Delivery place, or collect instead of deliver | The new place is saved. The AI never gives a freight price |
| Printing, payment terms, or anything the AI may not decide | It goes to the salesperson first |

The system always calculates the price and the total, never the AI.

#### What works today and what is missing

| Situation | Today | Where |
|---|---|---|
| Summary before the final quotation | It works, but the AI writes it in its own words, so the layout can differ each time | [deal.py:876](packages/kx-agent-framework/src/kx/agents/graphs/deal.py#L876) |
| New quantity or date | The AI repeats only that change, without a price. After the yes, a revised quotation goes to the salesperson, and the buyer has to agree again later | [deal.py:787](packages/kx-agent-framework/src/kx/agents/graphs/deal.py#L787) and [order_changes.py:227](packages/kx-core-crm/src/kx/crm/negotiation/order_changes.py#L227) |
| Other changes | They become a request for the salesperson, with no new summary | [deal.py:1098](packages/kx-agent-framework/src/kx/agents/graphs/deal.py#L1098) |
| Quotation with several products | The summary lists only the products and quantities, without prices or a total | [deal.py:919](packages/kx-agent-framework/src/kx/agents/graphs/deal.py#L919) |
| Change after the yes | The order is locked (your 19 Dec rule), so it goes to the salesperson | [negotiation/service.py:919](packages/kx-core-crm/src/kx/crm/negotiation/service.py#L919) |
| Before the first quotation | There is no summary in the chat. The quotation is drafted as soon as the details are complete | [tools/service.py:589](packages/kx-agent-framework/src/kx/agents/tools/service.py#L589) |

#### What to build

1. One fixed summary layout, filled by the system. The AI writes only the friendly first line.
2. Every change updates the saved order first, then the full summary is shown again.
3. Only a clear yes to the **latest** summary sends the quotation to the salesperson. A yes to an older one does not count.
4. For several products, the summary shows each line with its price, and one total.
5. The salesperson sees the confirmed summary and the list of changes on the approval.

#### The same summary before the first quotation (question 11)

The price is not approved yet at this point, so this summary has no price:

> Here is what I have for your quotation, Rohi:
>
> 2 units (200 pcs) of 6586 Aluminium Platter  
> Delivery to: Salem  
> Needed by: 6 January 2027
>
> Is everything correct, so our team can prepare your quotation?

---

## Your decisions (28 Dec, evening)

All questions are answered. The build started on 28 Dec, about 22:10.

| No. | Question | Your decision |
|---|---|---|
| 1 | What is built | Everything in this list, also the new flow (28). Telegram link first |
| 2 | What a Telegram link shows | The enquiry of the link, plus the buyer's last 5 older enquiries |
| 2b | Another name and another email or phone on a saved buyer's Telegram account | A separate buyer at once, no question. Staff see a note on both deals |
| 3 | A website visitor types a saved buyer's phone or email | Closed now: staff see it under that buyer, the website chat never shows or mentions earlier enquiries or prices |
| 4 | Who answers a price below the minimum | Only the manager or the MD |
| 5 | Who tells the buyer that a price is declined | **The AI, at once** (new; until now the salesperson) |
| 6 | A real question, such as "which one is best for vodka" | **The AI gives its suggestion at once, and the question also goes to the salesperson and the manager.** They check the AI's answer or give the right one. The request shows the buyer, the deal, the chat before and the AI's answer |
| 7 | Small things 20, 21, 22, 40, 41 and 43 | Yes |
| 8 | 091 and Sophina in the local data | Separate them after the fix. Sophina gets `developer@ptexports.com` back, and it is removed from Hamu |
| 9 | SRS | Only the lines that change, marked *(updated 28 Dec)* |
| 10 | Commits | Yes, on this PC only, while the work goes on. **New, 29 Dec, 22:55: once every task is finished, commit and push to the `Debug_Logs` branch.** Not before |
| 11 | When the full summary is shown | Before the first quotation (without a price) and before the final one |
| 12 | The buyer does not answer the first summary | **The quotation goes to the salesperson at once**, marked "not confirmed by the buyer". The AI asks the buyer more than once, but not again and again |
| 13 | A new price after a change | Shown at once when it comes from the price list, or was already offered or approved. After the yes it goes straight to the final quotation |
| 14 | A change after the yes | **The order stays locked. It opens only when the buyer asks for a change on that deal.** After the final quotation was sent, the deal then also moves back to Negotiation |
| 15 | A date or quantity change | On the Requests page for both. The manager gets an alert only when the salesperson is late |
| 16 | Delivery place for the automatic move | A city is enough |
| - | Test with the real AI | On a throwaway copy, at most $5. Then kxlocal is backed up and started with the new version |
| - | Telegram test | The bot may write to your own Telegram account |
| - | AI agents | A few, only to read and check. The build stays in one session |

## How I will check it

1. Tests for each fix, including the link opened by the same account, by a new account, and after being forwarded.
   Also a visitor with another name and email on the same Telegram account: they see only their own enquiry, and the saved buyer's details do not change.
   Also the question before the link: the buyer gives everything, gives only a name, or says no.
2. The same chat as today, message by message, on your local system with the real AI (this costs a little money).
3. For the new flow (28): two changes in one message, a change after the yes, a yes to an old summary, a quotation with several products, and a product without a price.
4. For the follow-up question (29): a change with something still missing, a change with nothing missing (no question), and a question the buyer did not answer before.
5. For the memory (30): two buyers on one Telegram account. The AI never mentions the other buyer's product, price or name.
6. Rizu's chat again, message by message: the date, 10 pots, the final quotation, Qatar and the city. Each one is saved, shown as a request, and right in the overview and in the form.
7. For the delivery question (42): each answer in its table, on the website and on Telegram.
8. For the manager's approval (44): approved, sent back for correction, rejected, and both steps approved by the manager, each seen from the salesperson's login.
9. For the stage (45): the same details given in a different order, with a different detail last each time, on the website, on Telegram, and typed by a salesperson in the CRM. Each time the deal moves once, and only one quotation or one pricing task is made. Also with one detail missing (it stays in New), with a buyer who refuses a detail, with a custom product, and with a buyer who has two orders.
10. For the channel (46 and 47): a buyer with three deals, a planned follow-up and a quotation waiting changes the channel in one chat, in normal words. Everything on all three deals follows, and each deal shows the change in its history. Also two website chats open at the same time, going back and forth: no new deal is opened.
11. The result expected for Sophina's chat: **one** price request with 60 kg and AED 300, visible in Requests, Inbox and notifications, and no false alert.
