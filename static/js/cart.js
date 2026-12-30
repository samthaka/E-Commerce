var updateBtn = document.getElementsByClassName('update-cart')

for(var i = 0; i < updateBtn.length; i++){
    updateBtn[i].addEventListener('click', function(){
        var productId = this.dataset.product
        var action = this.dataset.action
        updateUserOrder(productId, action)
    })
}


// Fetching number of items using this function

const updateUserOrder = (id, action) => {
    var url = '/updateitem/'

    fetch(url, {
        method: 'POST',
        headers: {
            'Content-Type':'application/json',
            'X-CSRFToken': csrftoken
        },
        body: JSON.stringify({'productId': id, 'action': action})
    })
    .then(async res => {
        const data = await res.json()
        if (!res.ok) {
            throw new Error(data.error || data)
        }
        return data
    })
    .then(() => {
        location.reload()
    })
    .catch(error => console.error("Could not update the cart.", error))
}