
from langgraph.types import interrupt

def user_interaction(state):
    """
    Pause the courtroom workflow and wait for user input.
    """

    user_response = interrupt({
        "message": "Courtroom is waiting for user interaction.",
        "trial_id": state["trial_id"],
        "available_actions": [
            "continue",
            "ask_judge",
            "submit_evidence"
        ]
    })

    return {
        "user_input": user_response,
        "pending_user_action": user_response.get("action"),
        "current_stage": "user_interaction_completed"
    }
