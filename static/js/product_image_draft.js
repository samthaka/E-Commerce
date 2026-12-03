(function () {
    const databaseName = "ecommerce-product-image-drafts";
    const storeName = "drafts";
    const statePrefix = "ecommerce-product-image-draft:";
    const latestDraftKey = `${statePrefix}latest-submitted`;
    const maxDraftAge = 24 * 60 * 60 * 1000;

    function clearLatestDraftAfterSuccessfulSave() {
        const messages = document.querySelectorAll(
            ".messagelist .success, .account-toast-success, .alert-success"
        );
        const successfulProductSave = Array.from(messages).some((message) => {
            const text = message.textContent.trim();
            return /^product (added|updated)\b/i.test(text)
                || /^the product\b.*\bwas (added|changed) successfully\.?$/i.test(text);
        });
        if (!successfulProductSave || !window.indexedDB) {
            return;
        }

        let key;
        try {
            key = window.sessionStorage.getItem(latestDraftKey);
            if (!key || window.sessionStorage.getItem(`${statePrefix}${key}`) !== "submitted") {
                return;
            }
        } catch (error) {
            console.error("Could not read the completed image draft state.", error);
            return;
        }

        const request = window.indexedDB.open(databaseName, 1);
        request.onerror = () => console.error(
            "Could not open browser storage to clear a completed image draft.",
            request.error
        );
        request.onsuccess = () => {
            const database = request.result;
            if (!database.objectStoreNames.contains(storeName)) {
                database.close();
                return;
            }

            const transaction = database.transaction(storeName, "readwrite");
            transaction.objectStore(storeName).delete(key);
            transaction.oncomplete = () => {
                try {
                    window.sessionStorage.removeItem(`${statePrefix}${key}`);
                    if (window.sessionStorage.getItem(latestDraftKey) === key) {
                        window.sessionStorage.removeItem(latestDraftKey);
                    }
                } catch (error) {
                    console.error("Could not clear the completed image draft state.", error);
                }
                database.close();
            };
            transaction.onerror = () => {
                console.error("Could not clear a completed image draft.", transaction.error);
                database.close();
            };
        };
    }

    function initialize() {
        clearLatestDraftAfterSuccessfulSave();
        const fileInput = document.querySelector('input[type="file"][name="image"]');
        if (!fileInput || !fileInput.form) {
            return;
        }

        const form = fileInput.form;
        const key = form.dataset.imageDraftKey || window.location.pathname;
        const stateKey = `${statePrefix}${key}`;
        let databasePromise;
        let previewUrl = null;
        let bypassSubmitHandler = false;

        let preview = form.querySelector("[data-product-image-preview]");
        if (!preview) {
            preview = document.createElement("div");
            preview.dataset.productImagePreview = "";
            const fieldContainer = fileInput.closest(".form-row, p") || fileInput.parentElement;
            fieldContainer.append(preview);
        }

        let status = form.querySelector("[data-image-draft-status]");
        if (!status) {
            status = document.createElement("p");
            status.dataset.imageDraftStatus = "";
            status.setAttribute("role", "status");
            status.setAttribute("aria-live", "polite");
            status.hidden = true;
            preview.after(status);
        }

        function announce(message) {
            status.textContent = message;
            status.hidden = !message;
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
                    request.onsuccess = () => {
                        const database = request.result;
                        const transaction = database.transaction(storeName, "readwrite");
                        const cursorRequest = transaction.objectStore(storeName).openCursor();
                        cursorRequest.onsuccess = () => {
                            const cursor = cursorRequest.result;
                            if (!cursor) {
                                return;
                            }
                            const savedAt = cursor.value.savedAt;
                            if (!savedAt || Date.now() - savedAt > maxDraftAge) {
                                cursor.delete();
                            }
                            cursor.continue();
                        };
                        transaction.oncomplete = () => resolve(database);
                        transaction.onerror = () => reject(
                            transaction.error || new Error("Could not clean expired image drafts.")
                        );
                    };
                    request.onerror = () => reject(request.error || new Error("Could not open browser storage."));
                    request.onblocked = () => reject(new Error("Browser storage is blocked."));
                });
            }
            return databasePromise;
        }

        function saveDraft(file) {
            return openDatabase().then((database) => new Promise((resolve, reject) => {
                const transaction = database.transaction(storeName, "readwrite");
                transaction.objectStore(storeName).put({
                    key,
                    blob: file,
                    name: file.name,
                    type: file.type,
                    lastModified: file.lastModified,
                    savedAt: Date.now(),
                });
                transaction.oncomplete = resolve;
                transaction.onerror = () => reject(transaction.error || new Error("Could not save the image draft."));
                transaction.onabort = () => reject(transaction.error || new Error("Could not save the image draft."));
            }));
        }

        function getDraft() {
            return openDatabase().then((database) => new Promise((resolve, reject) => {
                const transaction = database.transaction(storeName, "readonly");
                const request = transaction.objectStore(storeName).get(key);
                request.onsuccess = () => resolve(request.result || null);
                request.onerror = () => reject(request.error || new Error("Could not read the image draft."));
            }));
        }

        function deleteDraft() {
            return openDatabase().then((database) => new Promise((resolve, reject) => {
                const transaction = database.transaction(storeName, "readwrite");
                transaction.objectStore(storeName).delete(key);
                transaction.oncomplete = resolve;
                transaction.onerror = () => reject(transaction.error || new Error("Could not remove the image draft."));
                transaction.onabort = () => reject(transaction.error || new Error("Could not remove the image draft."));
            }));
        }

        function setDraftState(state) {
            try {
                window.sessionStorage.setItem(stateKey, state);
                if (state === "submitted") {
                    window.sessionStorage.setItem(latestDraftKey, key);
                }
                return true;
            } catch (error) {
                announce("This browser could not retain the selected image. If the form has errors, you may need to select it again.");
                return false;
            }
        }

        function getDraftState() {
            try {
                return window.sessionStorage.getItem(stateKey);
            } catch (error) {
                announce("This browser could not read the saved image state.");
                return null;
            }
        }

        function clearDraftState() {
            try {
                window.sessionStorage.removeItem(stateKey);
                if (window.sessionStorage.getItem(latestDraftKey) === key) {
                    window.sessionStorage.removeItem(latestDraftKey);
                }
            } catch (error) {
                announce("This browser could not clear the saved image state.");
            }
        }

        function showPreview(file) {
            if (previewUrl) {
                window.URL.revokeObjectURL(previewUrl);
            }
            previewUrl = window.URL.createObjectURL(file);
            const image = document.createElement("img");
            image.src = previewUrl;
            image.alt = `Selected product image: ${file.name}`;
            image.style.maxWidth = "240px";
            image.style.maxHeight = "240px";

            const caption = document.createElement("span");
            caption.textContent = file.name;
            caption.style.display = "block";
            preview.replaceChildren(image, caption);
            preview.style.display = "block";
        }

        function hasValidationErrors() {
            return Boolean(
                form.querySelector(".errorlist, .errornote")
                || document.querySelector(".errornote")
            );
        }

        async function restoreDraft() {
            const draft = await getDraft();
            if (!draft) {
                clearDraftState();
                return;
            }
            if (Date.now() - draft.savedAt > maxDraftAge) {
                await deleteDraft();
                clearDraftState();
                return;
            }

            const file = new File([draft.blob], draft.name, {
                type: draft.type,
                lastModified: draft.lastModified,
            });
            const transfer = new DataTransfer();
            transfer.items.add(file);
            fileInput.files = transfer.files;
            showPreview(file);
        }

        const draftState = getDraftState();
        if (draftState === "selected" || (draftState === "submitted" && hasValidationErrors())) {
            restoreDraft().catch(() => {
                announce("The selected image could not be restored from this browser. Please select it again.");
            });
        } else if (draftState === "submitted") {
            deleteDraft().catch(() => {
                announce("The saved image draft could not be cleared from this browser.");
            });
            clearDraftState();
        }

        fileInput.addEventListener("change", () => {
            const file = fileInput.files && fileInput.files[0];
            if (!file) {
                preview.replaceChildren();
                if (getDraftState()) {
                    clearDraftState();
                    deleteDraft().catch(() => {
                        announce("The previous image draft could not be cleared from this browser.");
                    });
                }
                return;
            }

            showPreview(file);
            setDraftState("selected");
            saveDraft(file).catch(() => {
                announce("The image preview is available, but this browser could not retain the file if the form has errors.");
            });
        });

        form.addEventListener("submit", (event) => {
            if (bypassSubmitHandler) {
                return;
            }
            const file = fileInput.files && fileInput.files[0];
            if (!file) {
                if (getDraftState()) {
                    clearDraftState();
                    deleteDraft().catch(() => {
                        announce("The saved image draft could not be cleared from this browser.");
                    });
                }
                return;
            }

            event.preventDefault();
            const submitter = event.submitter;
            saveDraft(file).then(() => {
                setDraftState("submitted");
            }).catch(() => {
                clearDraftState();
                announce("The image will be submitted, but this browser could not retain it if the form has errors.");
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

        window.addEventListener("pagehide", () => {
            if (previewUrl) {
                window.URL.revokeObjectURL(previewUrl);
            }
        });

        window.addEventListener("pageshow", (event) => {
            const file = fileInput.files && fileInput.files[0];
            if (event.persisted && file) {
                showPreview(file);
            }
        });
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", initialize, { once: true });
    } else {
        initialize();
    }
})();
