Database setup sucks, trips over itself when starting with a previously setup database. Fix pls
Nuke Containers and volumes nukes LLM model weights. That is too egregious and should be a separate button

It would be neat, if the frontend code was also prefixed in the tauri application output, the same way postgres and llama.cpp are

The buttons for embedding documents in the UI are not easily visible in the tiny sidebar anymore, we should redesign that.

Probably have the column selector seperated out and always visible
and allow expanding the sidebar as needed, if someone wants to do more with the columns. By default documents should be sorted by last accessed (i think that needs a new column)

Persist unfinished changes to a kind of "unfinished business" table, offer to recreate them on restart. Periodically clean up or evict after X unsaved changes have accumulated
