/* Run a validated single-binding compute shader on a Vulkan CPU device.
 * stdin and stdout hold one {left, right, result} triple per invocation.
 * The Python harness starts a fresh process for each bounded batch. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <vulkan/vulkan.h>

#define VK(call) do { VkResult rc = (call); if (rc != VK_SUCCESS) { \
    fprintf(stderr, "%s failed (%d)\n", #call, rc); return 1; } } while (0)

int main(int argc, char **argv) {
    uint32_t shader[4096], rows[32][3];
    if (argc != 2) return 1;
    FILE *f = fopen(argv[1], "rb");
    if (!f) return 1;
    size_t words = fread(shader, sizeof(*shader), 4096, f);
    if (!words || !feof(f)) return 1;
    fclose(f);
    size_t count = fread(rows, sizeof(rows[0]), 32, stdin);
    if (!count || ferror(stdin)) return 1;
    size_t bytes = count * sizeof(rows[0]);

    VkApplicationInfo app = {.sType=VK_STRUCTURE_TYPE_APPLICATION_INFO, .apiVersion=VK_API_VERSION_1_1};
    VkInstanceCreateInfo ic = {.sType=VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO, .pApplicationInfo=&app};
    VkInstance instance;
    VK(vkCreateInstance(&ic, NULL, &instance));
    VkPhysicalDevice devices[16], cpu = VK_NULL_HANDLE;
    uint32_t n = 16;
    VK(vkEnumeratePhysicalDevices(instance, &n, devices));
    for (uint32_t i=0; i<n; i++) {
        VkPhysicalDeviceProperties p;
        vkGetPhysicalDeviceProperties(devices[i], &p);
        if (p.deviceType == VK_PHYSICAL_DEVICE_TYPE_CPU) { cpu = devices[i]; break; }
    }
    if (!cpu) { fprintf(stderr, "Install a Vulkan CPU driver such as lavapipe\n"); return 1; }

    VkQueueFamilyProperties queues[32];
    n = 32;
    vkGetPhysicalDeviceQueueFamilyProperties(cpu, &n, queues);
    uint32_t family = 0;
    while (family<n && !(queues[family].queueFlags & VK_QUEUE_COMPUTE_BIT)) family++;
    if (family==n) return 1;
    float priority = 1;
    VkDeviceQueueCreateInfo qc = {.sType=VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO,
        .queueFamilyIndex=family, .queueCount=1, .pQueuePriorities=&priority};
    VkDeviceCreateInfo dc = {.sType=VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,
        .queueCreateInfoCount=1, .pQueueCreateInfos=&qc};
    VkDevice device;
    VK(vkCreateDevice(cpu, &dc, NULL, &device));
    VkQueue queue;
    vkGetDeviceQueue(device, family, 0, &queue);

    VkBufferCreateInfo bc = {.sType=VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,
        .size=bytes, .usage=VK_BUFFER_USAGE_STORAGE_BUFFER_BIT};
    VkBuffer buffer;
    VK(vkCreateBuffer(device, &bc, NULL, &buffer));
    VkMemoryRequirements req;
    vkGetBufferMemoryRequirements(device, buffer, &req);
    VkPhysicalDeviceMemoryProperties mem;
    vkGetPhysicalDeviceMemoryProperties(cpu, &mem);
    VkMemoryPropertyFlags flags = VK_MEMORY_PROPERTY_HOST_COHERENT_BIT | VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT;
    uint32_t index = 0;
    while (index<mem.memoryTypeCount && (!(req.memoryTypeBits & (1u<<index)) ||
           (mem.memoryTypes[index].propertyFlags & flags) != flags)) index++;
    if (index==mem.memoryTypeCount) return 1;
    VkMemoryAllocateInfo alloc = {.sType=VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,
        .allocationSize=req.size, .memoryTypeIndex=index};
    VkDeviceMemory memory;
    VK(vkAllocateMemory(device, &alloc, NULL, &memory));
    VK(vkBindBufferMemory(device, buffer, memory, 0));
    void *data;
    VK(vkMapMemory(device, memory, 0, bytes, 0, &data));
    memcpy(data, rows, bytes);

    VkDescriptorSetLayoutBinding binding = {.descriptorType=VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,
        .descriptorCount=1, .stageFlags=VK_SHADER_STAGE_COMPUTE_BIT};
    VkDescriptorSetLayoutCreateInfo lc = {.sType=VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO,
        .bindingCount=1, .pBindings=&binding};
    VkDescriptorSetLayout layout;
    VK(vkCreateDescriptorSetLayout(device, &lc, NULL, &layout));
    VkDescriptorPoolSize poolSize = {VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 1};
    VkDescriptorPoolCreateInfo pc = {.sType=VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO,
        .maxSets=1, .poolSizeCount=1, .pPoolSizes=&poolSize};
    VkDescriptorPool pool;
    VK(vkCreateDescriptorPool(device, &pc, NULL, &pool));
    VkDescriptorSetAllocateInfo sa = {.sType=VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO,
        .descriptorPool=pool, .descriptorSetCount=1, .pSetLayouts=&layout};
    VkDescriptorSet set;
    VK(vkAllocateDescriptorSets(device, &sa, &set));
    VkDescriptorBufferInfo info = {buffer, 0, bytes};
    VkWriteDescriptorSet write = {.sType=VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET,
        .dstSet=set, .descriptorCount=1, .descriptorType=VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,
        .pBufferInfo=&info};
    vkUpdateDescriptorSets(device, 1, &write, 0, NULL);

    VkShaderModuleCreateInfo sc = {.sType=VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO,
        .codeSize=words*sizeof(*shader), .pCode=shader};
    VkShaderModule module;
    VK(vkCreateShaderModule(device, &sc, NULL, &module));
    VkPipelineLayoutCreateInfo plc = {.sType=VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO,
        .setLayoutCount=1, .pSetLayouts=&layout};
    VkPipelineLayout pl;
    VK(vkCreatePipelineLayout(device, &plc, NULL, &pl));
    VkComputePipelineCreateInfo cc = {.sType=VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO,
        .layout=pl, .stage={.sType=VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO,
        .stage=VK_SHADER_STAGE_COMPUTE_BIT, .module=module, .pName="main"}};
    VkPipeline pipeline;
    VK(vkCreateComputePipelines(device, VK_NULL_HANDLE, 1, &cc, NULL, &pipeline));

    VkCommandPoolCreateInfo cpc = {.sType=VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,
        .queueFamilyIndex=family};
    VkCommandPool cp;
    VK(vkCreateCommandPool(device, &cpc, NULL, &cp));
    VkCommandBufferAllocateInfo ca = {.sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO,
        .commandPool=cp, .commandBufferCount=1};
    VkCommandBuffer cmd;
    VK(vkAllocateCommandBuffers(device, &ca, &cmd));
    VkCommandBufferBeginInfo begin = {.sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
    VK(vkBeginCommandBuffer(cmd, &begin));
    vkCmdBindPipeline(cmd, VK_PIPELINE_BIND_POINT_COMPUTE, pipeline);
    vkCmdBindDescriptorSets(cmd, VK_PIPELINE_BIND_POINT_COMPUTE, pl, 0, 1, &set, 0, NULL);
    vkCmdDispatch(cmd, (uint32_t)count, 1, 1);
    VkMemoryBarrier barrier = {.sType=VK_STRUCTURE_TYPE_MEMORY_BARRIER,
        .srcAccessMask=VK_ACCESS_SHADER_WRITE_BIT, .dstAccessMask=VK_ACCESS_HOST_READ_BIT};
    vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_PIPELINE_STAGE_HOST_BIT,
                         0, 1, &barrier, 0, NULL, 0, NULL);
    VK(vkEndCommandBuffer(cmd));
    VkSubmitInfo submit = {.sType=VK_STRUCTURE_TYPE_SUBMIT_INFO, .commandBufferCount=1,
        .pCommandBuffers=&cmd};
    VK(vkQueueSubmit(queue, 1, &submit, VK_NULL_HANDLE));
    VK(vkQueueWaitIdle(queue));
    memcpy(rows, data, bytes);
    vkUnmapMemory(device, memory);
    vkDestroyCommandPool(device, cp, NULL);
    vkDestroyPipeline(device, pipeline, NULL);
    vkDestroyPipelineLayout(device, pl, NULL);
    vkDestroyShaderModule(device, module, NULL);
    vkDestroyDescriptorPool(device, pool, NULL);
    vkDestroyDescriptorSetLayout(device, layout, NULL);
    vkDestroyBuffer(device, buffer, NULL);
    vkFreeMemory(device, memory, NULL);
    vkDestroyDevice(device, NULL);
    vkDestroyInstance(instance, NULL);
    return fwrite(rows, 1, bytes, stdout) != bytes;
}
