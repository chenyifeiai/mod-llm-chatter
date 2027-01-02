#ifndef MOD_LLM_CHATTER_DELIVERY_H
#define MOD_LLM_CHATTER_DELIVERY_H

void ProcessLLMDeliveryAsyncCallbacks();
void ResetLLMDeliveryAsyncState();
void DeliverPendingMessagesImpl();

#endif
