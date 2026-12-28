# Campus privacy supplement and store review

December 28, 2026 · Draft for the optional student photo workflow on `campus/random-photo-50`. Unpublished. No invitation, distribution or change to the current policy is authorized by this file. The release owner must resolve the questions at the end before using this copy.

## Website copy for review

### Joining Written on campus

Participation is optional and requires an invitation. You can start with a reply from ChatGPT, Claude or Gemini and skip the other connections. On a fresh account, choose **Continue with text only**. Review the reply in your assistant before copying it. Remove anything you want to keep private, including the optional writing guide or details about other people.

**Paste and save** sends the reply to Written. **Connect and save** starts a connection to a source you choose. Your device or the service may ask you for additional permission. Written saves the data you import and may save copies of source records with your account in Supabase in the United States. These transfers happen before you decide whether to use AI analysis. Interrupted uploads can resume.

### What a connection can include

- Calendars can include synced events, titles, dates, places, organizers, notes and links. Leave a calendar disconnected if it contains information you cannot share.
- Music, podcasts and video services can include your device library, play counts, playlists, subscriptions, recommendations and viewing activity.
- Games and learning services can include public profile details, followed channels, progress and playtime.
- Shopping and pet services can include orders, products, purchase dates, saved pet details and pet photos. For some shopping and streaming services, Written can keep your login in this iPhone’s Keychain for reconnecting. Sign out or use **Disconnect all** to remove it.

Written shows details for the selected service before you connect. The student app leaves out the separate Health and Location connections. Imported content can still include sensitive details and places.

### Choosing photos

Photos are optional. **Shuffle my photos** puts all the visible still photos iOS allows in random order on your iPhone. Connecting saves a count and a random selection reference. Hidden photos are excluded. Uploading images is off by default. If you want images in your full profile review, turn on the upload switch and check the count before tapping **Upload**. The upload starts from the same shuffled list and can include up to 9,975 photos. Alternatively, you can pick up to 25 images yourself. Written saves approved JPEG copies up to 400 KB each. Photo information can include the date, favorite status, dimensions and image type. With location information, Written may use Apple’s map and location services to identify the neighborhood, nearby places and distances. A new selection leaves earlier copies in your account.

### Optional photo questions

If you choose **Allow and continue**, your iPhone processes the shuffled selection for up to 30 seconds, finishing early if it reaches the end. Written sends the number of images with usable results and counts of their labels through the private queue to Amazon Bedrock in the United States. Questions take additional time to prepare. Slow or unavailable photos may be missed. You can skip questions or take longer to answer. Your answers can inform a separately approved full profile.

Choosing **False** saves a private correction. To remove it, open **Memories → Corrections**, tap **Undo** beside the statement, then confirm **Remove**. Written can consider the statement again in future profiles. Your current profile stays the same.

### Choosing AI analysis

After saving your reply, find **Connected to Personality** in **Grow**. If the row is collapsed, tap it to expand it. When analysis is available, tap **Review sources** to check which connections this import includes. You may see earlier connections too. Choose **Not now** to keep your saved data without starting analysis.

If you choose **Allow this analysis**, Written sends the saved reply, records from the listed sources, prior confirmations and eligible photos to Amazon Bedrock in the United States. Only selected photos still available and uploaded by the time you approve can be included. AI can read text visible in pictures. It prepares your Memories and questions and may suggest a hometown. Check the results for mistakes.

### Stopping analysis and removing imports

Your permission applies to this import for up to two hours. Saved data can remain after that period. To withdraw a pending full profile request, open **Grow** and tap **Stop analysis** under **Connected to Personality**. To stop a pending round of optional questions, tap **Stop analysis** under that source in **Grow**, then confirm **Stop this round**.

Reconnect if offline and check that the stop succeeded. If Written couldn’t confirm it, tap **Retry stop**. Work already sent to a provider cannot be recalled. Use **Disconnect all** to remove imported records and begin file cleanup. If Written reports an incomplete reset, try again with the same account. For help, contact [Written support](mailto:hello@written-stl.com).

### Stickers and sharing

When custom art is available, Written uses OpenAI separately to generate and review stickers. A city stamp uses a place name and can be reused for others from the same city. A pet painting uses the eligible pet photo or description you approve. The campus notebook is digital only. If you open a Stories draft in Instagram, Instagram receives your design. You decide whether to post it.

## Store disclosure worksheet

These are candidate data categories to reconcile with the signed binary and existing listing. They are not final answers for App Store Connect. Treat account imports and derived results as linked to the signed-in account during review. Confirm how every provider handles each category before submission.

| Feature | Data to review | Why Written uses it |
| --- | --- | --- |
| Account and invitation | Account identifier, email and profile fields | Authenticate, restrict campus access, keep account data separate |
| Personality and confirmations | Pasted text, assistant name, previous answers, derived profile and questions | Save the import and create Memories after approval |
| Optional connections | Calendar content, profile identifiers, media, gaming and learning activity, purchases, pet details and source copies | Import the services the student chooses |
| Selected photos | Photos, dates and photo attributes, places derived from location information, visible text | Save selected images and include eligible images in approved analysis |
| Custom art | City, pet photo or description, resulting images and review output | Generate and review stickers |
| Sharing and social surfaces | Exported design, any profile fields and photos visible to others | Open a draft and support the audience the user chooses, where offered |
| Operations | Consent records, account and import identifiers, failure records, diagnostics and usage | Honor withdrawal, run jobs and investigate failures |

## Decisions required before publication

1. Check the [source inventory](CAMPUS-SOURCES.md) against the signed build, data actually sent, third-party terms, provider settings, SDKs and logs. Verify exact locations and whether any data is retained, reused for training, shared for other purposes or used for tracking. Make no blanket promises.
2. Approve retention and deletion schedules for source copies, derived results, provider requests, logs, backups, city assets and account deletion. Add verified schedules and a working contact to the public page. Verify the contact and exercise both withdrawal and deletion.
3. Confirm which services, social surfaces and art options are enabled. Verify visibility from a second account, how credentials are removed, source permission records and which data each approval covers. Omit disabled features from published descriptions.
4. Reconcile the [existing privacy page](../web/en-us/privacy/index.html), especially its internal tester photo wording, profile processors, background refreshes and retention table. Review the app and store entries against the same approved revision before inviting students.
