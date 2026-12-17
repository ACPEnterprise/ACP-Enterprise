# Native customer file archive

Managers can archive a mistaken upload from **Photos & attachments**. Confirm the filename, date, file ID and caption before choosing **Confirm archive**. The change covers every linked location and job for this customer and branch. It preserves the original file, caption and links. Imported Housecall Pro evidence follows separate custody rules.

Archived files disappear from active lists and directory searches. The download endpoint rejects new requests, including requests with a previously saved file ID. Copies already downloaded or displayed elsewhere cannot be recalled.

Choose **Archived files** to search by filename, caption, file ID, type or location. Managers can inspect metadata and links. Restoring the file makes it available to everyone with file access for that customer and branch. The server verifies the original bytes before restoring. If an upload matches an archived file, **Find archived copy** opens the original record. Check its location links after restoring it. The duplicate upload does not add a new link.

If another user edits the caption, changes a job or location link, or changes visibility, an earlier confirmation can become stale. The server rejects a stale change and the file list refreshes. Check the current caption and links before confirming again. If the file no longer matches the current search, clear the filters and check both active and archived files.

If confirmation is interrupted, refresh and check both lists before trying again. A damaged file stays archived. Preserve the original and report its internal ID through the approved support channel.

## Link files to a job

On the job, open **Customer photos and documents**. The initial view shows the service location. A shared address never creates a job link.

- Choose **Only files linked to this job** to see job files across locations. Uploading in this view creates a customer file linked to the job. Select a location too if the file should appear under that property.
- Choose **Manage job links across customer files** to link an existing file or remove a link. A single file can belong to several jobs. Removing one link preserves the file and its other links.
- Choose **Customer files** for uploads without a job link. A retry retains the original job selection. Check its destination before retrying.
- In **Find a customer file**, enter an exact job number such as `JOB-000123` in the filename field. The linked job appears beside matching files for staff with job access.

From a saved file, choose **View linked jobs** to see all the jobs using it. Use **More linked jobs** to check the remaining pages. Open a job number and choose **Back to Customer** to return to the active file. To add a link, enter the exact job number, choose **Find job to link**, check the result, and choose **Link file to job**. Only jobs for this customer in this branch are eligible.

The archive and restore prompts refresh the job list for staff with job access. If the list is unavailable, retry or refresh the file before relying on it. A missing list does not establish that there are no links. Archiving hides the file across all its jobs. Removing an individual job link keeps the file available elsewhere.

A job link organizes a customer file. The file stays visible to customer readers in the branch. Managing links requires customer management and job read access. Archive and restore apply to the file across all of its links.

## Find file activity

In the customer timeline, choose **Photos and documents**. Select an event to open the file in the current branch. When an active lookup has no result, managers can check for that exact file in the archive. Use the file ID prefix to distinguish similar entries.

The timeline records new uploads, caption edits, job and location link changes, archives and restores. It omits filenames, captions, linked record IDs and file contents. Job link events require job access. Repeated requests that leave the file unchanged add no events. Older uploads and imported evidence do not acquire an invented activity history.

## Integrated qualification

Use an authorized test branch and disposable customer. Keep customer content and credentials out of logs.

1. Confirm migration `713f84cd5e62` follows `f6912854dc71` on the integrated revision. Confirm job link migration `e27a30c16bd9` follows the archive migration. Check tenant isolation on both tables with the application role.
2. Upload a fixture, caption it, and link two locations. Record its digest. Open it as a reader and close the preview.
3. Archive as a manager. As a reader, repeat filename and address searches and request the original file URL. Expect no result, no file bytes, and no permission to list archived files or restore one.
4. Confirm an unrelated file remains usable. Try uploading the same bytes under another name to a third location. Check that the archived original remains hidden and no new link appears.
5. Restore as a manager. Verify the exact digest, caption, and both original links. Confirm that a stale archive request from before the restore fails and a different branch cannot retrieve the file.
6. Link the file to two jobs at the same property. Confirm both filtered lists and exact job-number searches. Remove one link and verify the other list and property links survive. Open the linked job from the file and check that **Back to Customer** restores the active file. Repeat after archive and restore. Check that a different customer or branch cannot link the file and a customer-only reader sees no job relationship.
7. In two sessions, start an archive in one and change a job link in the other. Confirm the original request receives a conflict and the file remains available on the new job. Repeat for a location move and a caption change. Reconfirm using the refreshed details.
8. Check the file activity filter in the assigned branch after upload, an unchanged retry, a caption edit, linking, archiving and restoring. Confirm a reader without job access cannot see job changes and another branch sees none of these events. Verify that a failed upload leaves no timeline entry.

The API's `archive_version` covers visibility, caption and link changes. Use the version from the current file response. A single operation increments it once even when a duplicate upload links two destinations. An unchanged retry leaves the version alone. The archive table may contain active files that have never been hidden.

## Rollback

An older application may ignore archive state. Keep file access disabled during any rollback to software that cannot enforce it. The PostgreSQL downgrade checks all branches under an exclusive table lock and refuses to drop a populated archive table. A role subject to row filtering cannot certify that the table is empty. Preserve archive history and use a compatible forward fix if archive decisions exist.

The job link downgrade also locks its table and refuses to drop it while links exist. Preserve those links during recovery.
