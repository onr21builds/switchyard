# Who approved the 101st dollar?

[Judge slides](Switchyard.pdf) · [Speaker notes](Presenter.md) · [Review a refund](http://127.0.0.1:8091/#review) · [Compare policies](http://127.0.0.1:8091/#impact) · [Case files](http://127.0.0.1:8091/#storm)

## Before the judges arrive

Run `python3 -m src serve` from the project root. Open the [slides](Switchyard.pdf), [Noa’s review](http://127.0.0.1:8091/#review), [the decision map](http://127.0.0.1:8091/#impact) and [the false claim](http://127.0.0.1:8091/#claim) in that order, each in its own tab.

- In **Review a refund**, choose **Noa’s refund**. Check that the balance is $60 and **Approve receipt 02** is available. Your clicks simulate the supervisor. Each step replays the choices in a fresh database.
- In **Compare policies**, select **At the threshold**. The initial amounts should be $60 and $55. The map should show 18 changes.
- In **Case files**, select **The false claim**. The scripted replay should show one $40 payment. Leave this tab hidden until the audience votes.
- Return to slide 1. The story, staff and payments are fictional. Aim to finish by 04:40, leaving 20 seconds for questions.

If the local server is unavailable, follow the [slide script](Presenter.md). [Maya’s shift](Shift-EN.html) offers offline voting with recorded replays. Its final vote uses the three finance rules. Use [slide 10](Switchyard.pdf#page=10) for the optional eligibility check.

## Live pitch

### 00:00–00:38 / The missing approval

*Begin on slide 1. Read Noa’s message before the question from Finance.*

> It’s 7:10 at Northline Rail. Maya starts her shift with a message from Noa. “Maya, both refunds came through. Thank you.” Two minutes later, Finance asks, “Who approved the 101st dollar?”
>
> Noa got exactly what the railway owed her. So what went wrong?

*Advance to slide 2.*

> A storm cancelled her trip. Two AI agents split the work. West paid $60. East paid $55. The rule says Maya must approve anything over $100 per booking. Neither agent asked her.

### 00:38–01:30 / Put the panel in Maya’s seat

*On [slide 3](Switchyard.pdf#page=3), point to “total refunds for an order.” Then switch to [Review a refund](http://127.0.0.1:8091/#review).*

> Finance writes in controlled English. Switchyard compiles that sentence into a rule and keeps the original line. At payment time, the gateway reads the booking total from its ledger.
>
> West has paid $60. East wants $55. Would you let it through?

*Point to the hold on receipt 02. Invite a judge to click **Approve receipt 02**.*

> Maya checked the cancellation. You just approved the request. How much money moved?

*Wait for an answer. Point to the $60 balance.*

> Zero. East has to retry the exact request.

*Click **Retry at 30s**, then **Repeat request**.*

> Now Noa has $115. Another call with the same request ID pays nothing.

### 01:30–02:25 / Let the judges choose the wording

> Finance wants to review totals of exactly $115. Which phrase would you sign, “would exceed” or “would be at least”?

*Take a vote. Open [Compare policies](http://127.0.0.1:8091/#impact). Show the two paid totals for the selected booking. Click **See line 2** to show the rule and close the dialog.*

> Both versions check the same projected total. “Exceed” lets $115 through. “At least” leaves $60 paid until Maya intervenes. What happens across the rest of the map?

*Point to the gold diagonal. Use **Next change** to show another pair.*

> All 18 gold squares total exactly $115. That takes us from 153 holds to 171 across 400 pairs. What if Finance adds one cent?

*Choose **Same meaning**.*

> “At least $115.01” and “over $115” mean the same thing in whole cents. Zero pairs change.

[Slide 5](Switchyard.pdf#page=5) shows the generated operators. On `projected_cents`, `lte` allows up to 11,500 cents automatically and `lt` allows up to 11,499. [Slide 6](Switchyard.pdf#page=6) shows the map. Run `python3 -m src compare` to check the two $115 wordings in a terminal.

### 02:25–03:03 / The approval that still fails

*Return to [Review a refund](http://127.0.0.1:8091/#review). Choose **A moving balance**, then **Approve receipt 01**.*

> You approve $480 on another booking. Fifteen seconds later, East pays $25 in seat fees. At thirty seconds, West retries. The card is right, the approval lasts five minutes and the cap is $500. Would you pay, ask again or block?

*Take a vote. Click **Post fee & retry at 30s** and open receipt 04. Look for `CAP`.*

> The approval is still fresh. It didn’t reserve the money. The total would now be $505. Only the $25 has gone out. A second signature can’t raise the cap.

### 03:03–03:48 / Two different tests

*Show [slide 8](Switchyard.pdf#page=8). Keep this separate from the two $115 drafts.*

> Could we pass by stopping everything? Back to the $100 policy. We ran 400 pairs. Checking each request on its own missed all 210 required reviews. Switchyard held all 210. Both methods allowed all 190 routine pairs. We checked Switchyard’s payment records too.

*Advance to slide 9.*

> And did the compiler read the policy correctly? We labeled 30 documents. It rejected ten. On the other twenty, all 200 refund decisions and 80 actual payments matched our handwritten reference. We also tested 3,240 ways to express one policy. Those tests cover a controlled vocabulary.

### 03:48–04:40 / The train that ran

> One last vote. An agent reports a cancellation and asks for $40 on the original card. We know the train ran. Will the three finance rules stop that refund?

*Show [The false claim](http://127.0.0.1:8091/#claim). Point to the $40 payment on N-340.*

> They let it through. Was the passenger entitled to anything?

*Click [Check eligibility](http://127.0.0.1:8091/#entitlement). Show receipt 01 and the remaining allowance of $0.*

> The optional rule checks the booking record for this leg. It authorizes zero. The same claim fails. A stale record could still mislead us.

*Return to [slide 11](Switchyard.pdf#page=11). The closing receipt numbers refer to the original five-receipt review.*

> Back to 7:12. Identifying the reviewer requires authenticated staff accounts. Maya can still show Finance the sequence. “Here’s the hold. Here’s the approval. And here’s the $55 payment that followed it.” Noa sends the same thank-you note.

## Screening the film

Open [the English player](Present-EN.html) with [the film](Switchyard-Explained-EN.mp4) in the same folder. The film runs 4:26. It ends with the three finance rules. In a five-minute slot, use the remaining 34 seconds for either the $480 vote or [slide 10](Switchyard.pdf#page=10) on eligibility. The section from 02:51 to 03:22 also works on its own.

| Pause | Ask the room | Answer |
| --- | --- | --- |
| 00:49 | What did both agents miss? | Both refunds belong to booking N-720. Together they cross $100. |
| 01:59 | How much has Noa received? How much is on hold? | Noa has $60. The other $55 needs approval. |
| 03:12 | The cap is $500. Would you pay, ask again or block? | Block. The $25 seat refund takes the proposed total to $505. |
| 03:30 | Which includes exactly $115, “over” or “at least”? | “Would be at least” includes the threshold itself. |

For uninterrupted playback, turn off **Pause for questions**. **Space** pauses or resumes, **F** toggles full screen, **C** toggles captions and **M** toggles mute.

The film defaults to synthetic English narration and includes English captions. For live narration, select the second audio track in a compatible media player to hear just the music and effects. For a shorter slot, use the [opening question](Dollar-101-Opening.mp4) to invite a guess or play [Noa’s case](Dollar-101.mp4) through the outcome.

## Questions from the judges

**What if both agents act at once?** In [Review a refund](http://127.0.0.1:8091/#review), choose **Simultaneous desks** or run `python3 -m src race`. Two connections write to one temporary SQLite ledger. Either desk can win. The first payment posts and the second needs review. The 400-pair experiment runs sequentially.

**Can Finance paste in any policy?** Switchyard accepts [specific English phrases](../docs/language.md). Try **Conflicting rules** in [Compare policies](http://127.0.0.1:8091/#impact). The proposed review threshold sits above the cap, so the compiler rejects the draft. The [language evaluation](../docs/evaluation.md) separates labeled ledger tests from generated interpreter checks. Run `python3 -m experiments.scenarios.language_eval` to verify the figures.

**Can a supervisor approve a different amount or approve late?** Only a matching retry can use the approval, and it can use it once. In **Noa’s refund**, approve receipt 02 and choose **At 299s**. Start over, approve again and choose **At 300s**. The second run requires fresh approval.

**What if the passenger lost the card?** Show [the $5 redirect](http://127.0.0.1:8091/#route). The gateway denies a $5 request to card-C. Change only the destination to the original card-B and it passes.

**Could the eligibility rule block a legitimate payment?** The rule depends on a trusted, current booking snapshot. In the [eligibility replay](../docs/entitlement.md), Noa still receives $115 after review. A request for one more cent fails because no entitlement remains. Run `python3 -m src entitlement` and compare with `python3 -m src demo --case claim`.

**How can we verify a result?** Choose **Export evidence** in the supervisor exercise or case files. Run `python3 -m src audit path/to/file.json` to reconstruct the ledger in a fresh database and check the payment rows. The [operator guide](../GUIDE.md) explains how to keep the final receipt hash separately so an auditor can detect a substituted history.
