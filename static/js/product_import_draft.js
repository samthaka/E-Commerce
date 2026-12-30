(function () {
    const databaseName = "ecommerce-product-import-drafts";
    const storeName = "drafts";
    const statePrefix = "ecommerce-product-import-draft:";
    const latestDraftKey = `${statePrefix}latest-submitted`;
    const maxDraftAge = 24 * 60 * 60 * 1000;
    let databasePromise;

    function stateKeyFor(key) {
        return `${statePrefix}${key}`;
    }

    function openDatabase() {
        if (!window.indexedDB) {
            return Promise.reject(new Error("Browser storage is unavailable."));
        }
        if (!databasePromise) {
            databasePromise = new Promise((resolve, reject) => {
                const request = window.indexedDB.open(databaseName, 1);
                request.onupgradeneeded = () => {
                    if (!request.result.objectStoreNames.contains(storeName)) {
                        request.result.createObjectStore(storeName, { keyPath: "key" });
                    }
                };
                request.onsuccess = () => resolve(request.result);
                request.onerror = () => reject(
                    request.error || new Error("Could not open browser storage.")
                );
                request.onblocked = () => reject(new Error("Browser storage is blocked."));
            });
        }
        return databasePromise;
    }

    function deleteDraft(key) {
        return openDatabase().then((database) => new Promise((resolve, reject) => {
            const transaction = database.transaction(storeName, "readwrite");
            transaction.objectStore(storeName).delete(key);
            transaction.oncomplete = resolve;
            transaction.onerror = () => reject(
                transaction.error || new Error("Could not clear the product import draft.")
            );
            transaction.onabort = () => reject(
                transaction.error || new Error("Could not clear the product import draft.")
            );
        }));
    }

    function clearDraftState(key) {
        try {
            window.sessionStorage.removeItem(stateKeyFor(key));
            if (window.sessionStorage.getItem(latestDraftKey) === key) {
                window.sessionStorage.removeItem(latestDraftKey);
            }
        } catch (error) {
            console.error("Could not clear the product import draft state.", error);
        }
    }

    function clearLatestDraftAfterSuccessfulImport() {
        const messages = document.querySelectorAll(".messagelist .success");
        const successShown = Array.from(messages).some((message) => (
            /^Successfully imported \d+ product\(s\)\.$/i.test(message.textContent.trim())
        ));
        if (!successShown || !window.indexedDB) {
            return;
        }

        let key;
        try {
            key = window.sessionStorage.getItem(latestDraftKey);
            if (!key || window.sessionStorage.getItem(stateKeyFor(key)) !== "submitted") {
                return;
            }
        } catch (error) {
            console.error("Could not read the completed product import draft state.", error);
            return;
        }

        deleteDraft(key).then(() => {
            clearDraftState(key);
        }).catch((error) => {
            console.error("Could not clear the completed product import draft.", error);
        });
    }

    function initialize() {
        clearLatestDraftAfterSuccessfulImport();

        const fileInput = document.querySelector(
            'input[type="file"][name="product_files"]'
        );
        if (!fileInput || !fileInput.form) {
            return;
        }

        const form = fileInput.form;
        const key = form.dataset.importDraftKey || window.location.pathname;
        const stateKey = stateKeyFor(key);
        let bypassSubmitHandler = false;
        let submitPending = false;

        let status = form.querySelector("[data-import-draft-status]");
        if (!status) {
            status = document.createElement("p");
            status.dataset.importDraftStatus = "";
            status.setAttribute("role", "status");
            status.setAttribute("aria-live", "polite");
            status.hidden = true;
            const fieldContainer = fileInput.closest(".form-row") || fileInput.parentElement;
            fieldContainer.append(status);
        }

        function announce(message) {
            status.textContent = message;
            status.hidden = !message;
        }

        function setDraftState(state) {
            try {
                window.sessionStorage.setItem(stateKey, state);
                if (state === "submitted") {
                    window.sessionStorage.setItem(latestDraftKey, key);
                }
                return true;
            } catch (error) {
                announce("This browser could not retain the selected folder state.");
                return false;
            }
        }

        function getDraftState() {
            try {
                return window.sessionStorage.getItem(stateKey);
            } catch (error) {
                announce("This browser could not read the saved folder state.");
                return null;
            }
        }

        function saveDraft(files) {
            const savedFiles = Array.from(files, (file) => ({
                blob: file,
                name: file.name,
                type: file.type,
                lastModified: file.lastModified,
            }));
            return openDatabase().then((database) => new Promise((resolve, reject) => {
                const transaction = database.transaction(storeName, "readwrite");
                transaction.objectStore(storeName).put({
                    key,
                    files: savedFiles,
                    savedAt: Date.now(),
                });
                transaction.oncomplete = resolve;
                transaction.onerror = () => reject(
                    transaction.error || new Error("Could not save the selected folder.")
                );
                transaction.onabort = () => reject(
                    transaction.error || new Error("Could not save the selected folder.")
                );
            }));
        }

        function getDraft() {
            return openDatabase().then((database) => new Promise((resolve, reject) => {
                const transaction = database.transaction(storeName, "readonly");
                const request = transaction.objectStore(storeName).get(key);
                request.onsuccess = () => resolve(request.result || null);
                request.onerror = () => reject(
                    request.error || new Error("Could not read the saved folder.")
                );
            }));
        }

        function hasValidationErrors() {
            return Boolean(
                form.querySelector(".errorlist, .errornote, .messagelist .warning")
                || document.querySelector(".errornote")
            );
        }

        async function restoreDraft() {
            const draft = await getDraft();
            if (!draft) {
                clearDraftState(key);
                return;
            }
            if (!draft.savedAt || Date.now() - draft.savedAt > maxDraftAge) {
                await deleteDraft(key);
                clearDraftState(key);
                announce("The saved folder expired. Please select it again.");
                return;
            }
            if (!Array.isArray(draft.files) || !draft.files.length) {
                throw new Error("The saved folder does not contain any files.");
            }

            const transfer = new DataTransfer();
            for (const savedFile of draft.files) {
                const file = new File([savedFile.blob], savedFile.name, {
                    type: savedFile.type,
                    lastModified: savedFile.lastModified,
                });
                transfer.items.add(file);
            }
            fileInput.files = transfer.files;
        }

        const draftState = getDraftState();
        if (draftState === "selected" || (draftState === "submitted" && hasValidationErrors())) {
            restoreDraft().catch((error) => {
                console.error("Could not restore the selected product folder.", error);
                announce("The selected folder could not be restored from browser storage. Please select it again.");
            });
        } else if (draftState === "submitted") {
            deleteDraft(key).then(() => {
                clearDraftState(key);
            }).catch((error) => {
                console.error("Could not clear a completed product import draft.", error);
            });
        }

        fileInput.addEventListener("change", () => {
            const files = Array.from(fileInput.files || []);
            clearDraftState(key);
            if (!files.length) {
                deleteDraft(key).catch((error) => {
                    console.error("Could not clear the previous product import draft.", error);
                    announce("The previous folder selection could not be cleared from browser storage.");
                });
                return;
            }

            saveDraft(files).then(() => {
                if (setDraftState("selected")) {
                    announce(`${files.length} file(s) saved in browser storage for this import.`);
                }
            }).catch((error) => {
                clearDraftState(key);
                console.error("Could not save the selected product folder.", error);
                announce("The folder is selected, but could not be saved in browser storage. If there are import errors, you may need to select it again.");
            });
        });

        form.addEventListener("submit", (event) => {
            if (bypassSubmitHandler) {
                return;
            }
            if (submitPending) {
                event.preventDefault();
                return;
            }

            const files = Array.from(fileInput.files || []);
            if (!files.length) {
                if (getDraftState()) {
                    clearDraftState(key);
                    deleteDraft(key).catch((error) => {
                        console.error("Could not clear the saved product import draft.", error);
                    });
                }
                return;
            }

            event.preventDefault();
            submitPending = true;
            const submitter = event.submitter;
            saveDraft(files).then(() => {
                setDraftState("submitted");
            }).catch((error) => {
                console.error("Could not save the submitted product folder.", error);
                clearDraftState(key);
                announce("The folder will be submitted, but could not be saved in browser storage if import errors need correction.");
            }).finally(() => {
                bypassSubmitHandler = true;
                if (typeof form.requestSubmit === "function") {
                    if (submitter && submitter.form === form) {
                        form.requestSubmit(submitter);
                    } else {
                        form.requestSubmit();
                    }
                } else {
                    HTMLFormElement.prototype.submit.call(form);
                }
            });
        });
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", initialize, { once: true });
    } else {
        initialize();
    }
})();
