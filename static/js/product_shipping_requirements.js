(function () {
    const digitalField = document.getElementById("id_digital");
    if (!digitalField) {
        return;
    }

    const shippingFields = [
        "shipping_weight",
        "shipping_length",
        "shipping_width",
        "shipping_height",
    ];

    function updateRequirements() {
        const isDigital = digitalField.type === "checkbox"
            ? digitalField.checked
            : ["true", "2", "yes", "on"].includes(digitalField.value.toLowerCase());

        shippingFields.forEach((fieldName) => {
            const input = document.getElementById(`id_${fieldName}`);
            const label = document.querySelector(`label[for="id_${fieldName}"]`);
            if (input) {
                input.required = !isDigital;
            }
            if (label) {
                label.classList.toggle("required", !isDigital);
            }
        });
    }

    digitalField.addEventListener("change", updateRequirements);
    updateRequirements();
})();
