# Native customer file archive

Managers can archive a mistaken upload from **Photos & attachments**. Confirm the filename, date, file ID and caption before choosing **Confirm archive**. The change covers every location linked to this file for this customer and branch. It preserves the original file, caption and location links. Imported Housecall Pro evidence follows separate custody rules.

Archived files disappear from active lists and directory searches. The download endpoint rejects new requests, including requests with a previously saved file ID. Copies already downloaded or displayed elsewhere cannot be recalled.

Choose **Archived files** to search by filename, caption, file ID, type or location. Managers can inspect metadata and links. Restoring the file makes it available to everyone with file access for that customer and branch. The server verifies the original bytes before restoring. If an upload matches an archived file, **Find archived copy** opens the original record. Check its location links after restoring it. The duplicate upload does not add a new link.

If confirmation is interrupted, refresh and check both lists before trying again. A damaged file stays archived. Preserve the original and report its internal ID through the approved support channel.

## Integrated qualification

Use an authorized test branch and disposable customer. Keep customer content and credentials out of logs.

1. Confirm migration `713f84cd5e62` follows `f6912854dc71` on the integrated revision. Check tenant isolation on the archive table with the application role.
2. Upload a fixture, caption it, and link two locations. Record its digest. Open it as a reader and close the preview.
3. Archive as a manager. As a reader, repeat filename and address searches and request the original file URL. Expect no result, no file bytes, and no permission to list archived files or restore one.
4. Confirm an unrelated file remains usable. Try uploading the same bytes under another name to a third location. Check that the archived original remains hidden and no new link appears.
5. Restore as a manager. Verify the exact digest, caption, and both original links. Confirm that a stale archive request from before the restore fails and a different branch cannot retrieve the file.

## Rollback

An older application may ignore archive state. Keep file access disabled during any rollback to software that cannot enforce it. The PostgreSQL downgrade checks all branches under an exclusive table lock and refuses to drop a populated archive table. A role subject to row filtering cannot certify that the table is empty. Preserve archive history and use a compatible forward fix if archive decisions exist.
